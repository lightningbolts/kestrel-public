from typing import Any

from scripts.checks.drizzle_snapshot import differences


def table(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "t",
        "schema": "app",
        "columns": {"id": {"name": "id", "type": "uuid", "notNull": True}},
        "indexes": {
            "t_ix": {"name": "t_ix", "columns": [{"expression": "id", "opclass": "uuid_ops"}]}
        },
        "uniqueConstraints": {"t_key": {"name": "t_key", "nullsNotDistinct": True}},
        "policies": {"p": {"name": "p"}},
        "isRLSEnabled": True,
    }
    base.update(over)
    return {"tables": {"app.t": base}}


def test_known_pull_defects_and_policies_are_ignored() -> None:
    pulled = table(
        indexes={"t_ix": {"name": "t_ix", "columns": [{"expression": "id"}]}},
        uniqueConstraints={"t_key": {"name": "t_key", "nullsNotDistinct": False}},
        policies={},
        isRLSEnabled=False,
    )
    assert differences(table(), pulled) == []


def test_column_change_is_reported() -> None:
    pulled = table(columns={"id": {"name": "id", "type": "text", "notNull": True}})
    found = differences(table(), pulled)
    assert len(found) == 1 and found[0].startswith("app.t.columns.id")


def test_missing_table_is_reported() -> None:
    assert differences(table(), {"tables": {}}) == ["app.t: only in the snapshot"]
    assert differences({"tables": {}}, table()) == ["app.t: only in the database"]
