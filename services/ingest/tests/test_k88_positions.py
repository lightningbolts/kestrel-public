"""K-88 graded positions (decision 0141): the scale ingest reads matches the database's."""

from __future__ import annotations

import re
from pathlib import Path

from kestrel_ingest import positions as graded

SCHEMA = Path(__file__).resolve().parents[3] / "packages/schema/schema.sql"
TS = Path(__file__).resolve().parents[3] / "packages/schema/src/positions.ts"


def test_grades_match_the_check_constraint() -> None:
    sql = SCHEMA.read_text()
    m = re.search(r"grade text not null check \(grade in \(([^)]*)\)\)", sql)
    assert m, "app.positions grade check not found"
    assert tuple(re.findall(r"'([a-z_]+)'", m.group(1))) == graded.GRADES


def test_grades_and_labels_match_the_shared_typescript_scale() -> None:
    ts = TS.read_text()
    block = ts.split("export const GRADES = [", 1)[1].split("]", 1)[0]
    assert tuple(re.findall(r'"([a-z_]+)"', block)) == graded.GRADES
    for grade, word in graded.LABELS.items():
        assert f'{grade}: "{word}"' in ts
    assert set(graded.LABELS) == set(graded.GRADES)


def test_legacy_amend_reads_as_support_if_amended() -> None:
    assert graded.from_legacy("amend") == "support_if_amended"
    assert graded.label("amend") == "Support if amended"
    assert graded.from_legacy("oppose") == "oppose"


def test_stance_line_names_each_client() -> None:
    line = graded.stance_line([("neutral", None), ("oppose_unless_amended", "Washington Nurses")])
    assert line == "Neutral; Oppose unless amended for Washington Nurses"
    for grade in graded.GRADES:
        assert graded.stance_line([(grade, "X")]) == f"{graded.LABELS[grade]} for X"
