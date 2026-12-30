"""One writer for core bills (AGENTS.md rules 2 and 26, decision 0008).

Every source (the Washington fast adapter, the Open States backfill, and the govinfo
BILLSTATUS import) returns a `BillSnapshot`, and `pipeline/commit.py` is the only module that
writes bill rows or records events. This scans the source tree for SQL that writes those tables
anywhere else. The DB tests for the Open States backfill and the BILLSTATUS import also check at
run time that every bill goes through `pipeline.commit` (test_openstates_backfill.py and
test_k04_backfill_db.py, `test_every_bill_goes_through_the_shared_committer`). The carried-over
bill merge (decision 0389) is the one other module, and it only moves and drops rows.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).parents[1] / "src" / "kestrel_ingest"

# The tables a bill snapshot fills, and the event log.
BILL_TABLES = (
    "bills",
    "bill_source_ids",
    "bill_actions",
    "bill_sponsors",
    "bill_versions",
    "bill_events",
    "votes",
    "vote_casts",
    "committees",
    "hearings",
    "hearing_items",
    # K-17: the sections of a version's text are the base of amendment drafts, keyed by id from
    # app.amendment_drafts, so one writer keeps their ids stable (set_version_sections).
    "bill_version_sections",
)
WRITE = re.compile(
    r"\b(?:insert\s+into|update|delete\s+from)\s+(core\.(?:" + "|".join(BILL_TABLES) + r"))\b",
    re.I,
)
# A call in SQL ('select core.record_event(%s, ...'), not a mention in a docstring.
RECORD_EVENT = re.compile(r"core\.record_event\s*\(\s*[%']", re.I)


def modules() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


# The one other writer: the merge of a carried-over bill's two stored copies (K-316, decision
# 0389). It writes no snapshot; it moves rows the copies already hold onto one bill and deletes
# the rest, so it may update and delete these tables but never insert into one.
MERGE = "merge_carryover.py"
INSERT = re.compile(
    r"\binsert\s+into\s+(core\.(?:" + "|".join(BILL_TABLES) + r"))\b|\binsert\s+into\s+core\.\{",
    re.I,
)


def test_only_the_committer_writes_bill_tables() -> None:
    found: dict[str, set[str]] = {}
    for path in modules():
        hits = {m.group(1).lower() for m in WRITE.finditer(path.read_text())}
        if hits:
            found[path.relative_to(SRC).as_posix()] = hits
    assert set(found) == {"pipeline/commit.py", MERGE}, found
    assert "core.bills" in found["pipeline/commit.py"]


def test_the_carryover_merge_only_moves_and_drops_rows() -> None:
    assert not INSERT.search((SRC / MERGE).read_text())


def test_only_the_committer_records_events() -> None:
    found = {p.relative_to(SRC).as_posix() for p in modules() if RECORD_EVENT.search(p.read_text())}
    assert found == {"pipeline/commit.py"}


def test_every_bill_source_uses_the_committer() -> None:
    for module, name in (
        ("openstates/backfill.py", "commit_snapshot"),
        ("openstates/live.py", "commit_snapshot"),  # the K-06 scraper runner's normalizer
        ("congress/store.py", "write_snapshot"),
        ("pipeline/runner.py", "commit_snapshot"),  # runs the Washington fast adapter
        ("congress/live.py", "run_refs"),  # the BILLSTATUS feed, through the runner
        ("congress/live.py", "commit_bill_votes"),  # House and Senate roll calls (K-07)
    ):
        text = (SRC / module).read_text()
        assert re.search(
            rf"from kestrel_ingest\.pipeline\.(?:commit|runner) import [^\n]*\b{name}\b", text
        ), module


def test_one_stage_machine_and_one_snapshot_model() -> None:
    # K-04's stage machine and K-03's writer are gone (decision 0008).
    assert not (SRC / "stage.py").exists()
    assert not (SRC / "normalize.py").exists()
    defs = {
        p.relative_to(SRC).as_posix()
        for p in modules()
        if re.search(r"^class BillSnapshot\b", p.read_text(), re.M)
    }
    assert defs == {"snapshot.py"}
