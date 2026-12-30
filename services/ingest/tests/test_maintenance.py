"""The daily partition maintenance runs on a migrated database and keeps future partitions."""

import os

from kestrel_ingest import maintenance

DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
URL = f"postgres://kestrel:kestrel@{os.environ.get('KESTREL_DB_HOST', 'localhost')}:5432/{DB}"


def future_partitions() -> int:
    conn = maintenance.connect(URL)
    try:
        cur = conn.cursor()
        cur.execute(
            """select count(*)
               from partman.show_partitions('core.bill_events') p
               join lateral partman.show_partition_info(
                 p.partition_schemaname || '.' || p.partition_tablename) i on true
               where i.child_start_time > now()"""
        )
        return int(cur.fetchone()[0])
    finally:
        conn.close()


def test_maintenance_runs_and_keeps_three_months_ahead() -> None:
    maintenance.run_partman_maintenance(URL)
    maintenance.run_partman_maintenance(URL)  # a second run the same day changes nothing
    assert future_partitions() >= 3
