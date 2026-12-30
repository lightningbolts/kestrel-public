"""K-1045 (decision 0916): the dashboards job's housing/house stem-collision copy.

The cases in packages/schema/fixtures/stem_collision_cases.json run here and in the web and
ingest tests, so the copies cannot drift. The stored topic keys are compared with the shared
topic_keys.json fixture, which the web test also checks.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from kestrel_ml.dashboards.stem_collision import collides, collision_case, topic_key
from kestrel_ml.dashboards.topics import TOPICS
from test_dashboards import DB, _admin, _connect

from scripts.testing import scratch_db as scratch_dbs

ROOT = Path(__file__).resolve().parents[3]
CASES = json.loads(
    (ROOT / "packages" / "schema" / "fixtures" / "stem_collision_cases.json").read_text()
)["cases"]
TOPIC_KEYS = json.loads(
    (ROOT / "packages" / "schema" / "fixtures" / "topic_keys.json").read_text()
)["keys"]


def _quote_array(values: list[str]) -> str:
    return (
        "{"
        + ",".join('"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values)
        + "}"
    )


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_dm{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


def test_the_rule_agrees_with_every_shared_case(db: str) -> None:
    conn = _connect(db, "kestrel")
    try:
        cur = conn.cursor()
        q = "websearch_to_tsquery('english', %s)"
        sql = (
            "select (to_tsvector('english', concat_ws(' ', b.identifier, b.title,"
            " b.description, core.subjects_text(b.subjects))) @@ "
            + q
            + f" and (not %s or {collision_case('b', q)}))"
            " from (values (%s::text, %s::text, %s::text, %s::text[]))"
            " as b(identifier, title, description, subjects)"
        )
        for case in CASES:
            cur.execute(
                sql,
                (
                    case["query"],
                    collides(case["query"]),
                    case["query"],
                    "HB 1",
                    case["title"],
                    case["description"] or "",
                    _quote_array(case["subjects"]),
                ),
            )
            row = cur.fetchone()
            assert bool(row[0]) is case["expected"], case["name"]
    finally:
        conn.close()


def test_the_stored_keys_match_the_web_keys_for_all_22_topics() -> None:
    assert len(TOPICS) == 22
    assert {value: topic_key(words) for value, _label, words in TOPICS} == TOPIC_KEYS
