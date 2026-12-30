"""Run a revision's SQL file in the migration's transaction.

pg8000's extended protocol takes one statement per call, so the file goes through the simple
query protocol, which accepts many statements and dollar-quoted function bodies.
"""

from pathlib import Path

from alembic import op


def run_sql_file(revision_file: str) -> None:
    sql = Path(revision_file).with_suffix(".sql").read_text(encoding="utf-8")
    bind = op.get_bind()
    bind.exec_driver_sql("select 1")  # makes pg8000 open the transaction before the raw call
    bind.connection.driver_connection.execute_simple(sql)  # type: ignore[union-attr]
