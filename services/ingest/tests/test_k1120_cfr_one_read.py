"""A CFR title's stored state is read once, not section by section (K-1120).

The recorded Title 3 file of K-942, and small titles built in the same form, loaded through the
real LiveGetter on a copy of the migrated database; no test calls a source (rule 14). They check
that an unchanged title costs the same statements whatever its size, and that every kind of
change writes the rows, counts, and events the section-by-section loader wrote.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import test_k942_federal_rules as us
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.rules import load, store, us_cfr
from test_k942_federal_rules import conn as conn  # noqa: F401

LATER = date(2026, 12, 29)
BASE = "https://www.govinfo.gov/bulkdata"
Sections = dict[str, tuple[str, str]]  # number -> (heading, body)


def title_xml(title: int, sections: Sections, auth: str = "5 U.S.C. 301") -> bytes:
    divs = "".join(
        f'<DIV8 N="§ {n}" NODE="x" TYPE="SECTION"><HEAD>§ {n} {head}</HEAD><P>{body}</P></DIV8>'
        for n, (head, body) in sections.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" ?>'
        f"<DLPSTEXTCLASS><HEADER><FILEDESC><TITLESTMT><TITLE>Title {title}: Test</TITLE>"
        f'</TITLESTMT><PUBLICATIONSTMT><IDNO TYPE="title">{title}</IDNO></PUBLICATIONSTMT>'
        "</FILEDESC></HEADER><TEXT><BODY><ECFRBRWS>"
        f'<DIV1 N="1" NODE="{title}:1" TYPE="TITLE"><HEAD>Title {title}</HEAD>'
        '<DIV3 N="I" NODE="x" TYPE="CHAPTER"><HEAD>CHAPTER I—TEST CHAPTER</HEAD>'
        '<DIV5 N="1" NODE="x" TYPE="PART"><HEAD>PART 1—TEST PART</HEAD>'
        f"<AUTH><HED>Authority:</HED><PSPACE>{auth}.</PSPACE></AUTH>{divs}"
        "</DIV5></DIV3></DIV1></ECFRBRWS></BODY></TEXT></DLPSTEXTCLASS>"
    ).encode()


def many(n: int) -> Sections:
    return {f"1.{i}": (f"Heading {i}.", f"Body {i}.") for i in range(1, n + 1)}


def xml_url(title: int) -> str:
    return f"{BASE}/ECFR/title-{title}/ECFR-title{title}.xml"


def site(titles: dict[int, bytes], stamp: str = "01-Dec-2026 10:00") -> us.FakeClient:
    files: dict[str, bytes] = {}
    root = []
    for title, xml in titles.items():
        folder = f"{BASE}/json/ECFR/title-{title}"
        root.append(
            {
                "cfrTitle": title,
                "name": f"Title {title}",
                "formattedLastModifiedTime": stamp,
                "link": folder,
            }
        )
        files[folder] = json.dumps(
            {"files": [{"name": f"ECFR-title{title}.xml", "link": xml_url(title)}]}
        ).encode()
        files[xml_url(title)] = xml
    files[us_cfr.ROOT] = json.dumps({"files": root}).encode()
    return us.FakeClient(files)


@contextmanager
def statements(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Every statement a cursor sends."""
    sent: list[str] = []
    execute = pg8000.dbapi.Cursor.execute

    def spy(self: Any, operation: str, *args: Any, **kwargs: Any) -> Any:
        sent.append(operation)
        return execute(self, operation, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(pg8000.dbapi.Cursor, "execute", spy)
        yield sent


def run_cfr(
    conn: Any,  # noqa: F811
    tmp: Path,
    client: us.FakeClient,
    kind: str = "live",
    *,
    day: date = LATER,
    force: bool = False,
) -> dict[str, int]:
    """One run's counts, without the fetch and byte counts."""
    run = Run(conn, us_cfr.ADAPTER, kind, us.US)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, us_cfr.ADAPTER, client)
    load.load_cfr(conn, run, get, force=force, today=day)
    run.finish()
    conn.commit()
    assert run.errors == [], run.errors
    keep = ("nodes_", "texts_", "statute_refs_", "events_", "walk_")
    return {k: v for k, v in run.counts.items() if k.startswith(keep)}


def changed_rows(before: dict[str, Any], after: dict[str, Any]) -> dict[str, int]:
    """How many rows of each table are new or different."""
    out = {t: len(set(map(repr, after[t])) - set(map(repr, before[t]))) for t in after}
    return {t: n for t, n in out.items() if n}


NODE = (
    "select heading, parent_cite, status, removed_at is not null, source_url, last_run_id"
    " from core.rule_nodes where code = 'cfr' and cite = %s"
)
TEXTS = (
    "select title, body, as_of from core.rule_texts where code = 'cfr' and cite = %s order by as_of"
)


# --- the trips --------------------------------------------------------------------------------


def test_an_unchanged_title_costs_the_same_statements_whatever_its_size(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: dict[int, int] = {}
    for title, size in ((7, 5), (8, 60)):
        xml = title_xml(title, many(size))
        run_cfr(conn, tmp_path, site({title: xml}), "backfill", day=us.DAY)
        before = us.snapshot(conn)
        client = site({title: xml}, stamp="28-Dec-2026 10:00")
        with statements(monkeypatch) as seen:
            counts = run_cfr(conn, tmp_path, client)
        sent[size] = len(seen)
        assert not any("body" in s or "history" in s for s in seen if "select" in s)
        # The two chapter-level nodes and the sections; the title node takes the new stamp.
        assert counts == {
            "nodes_unchanged": size + 2,
            "texts_unchanged": size,
            "nodes_stamped": 1,
            "statute_refs_added": 0,
            "statute_refs_deleted": 0,
            "walk_complete": 1,
        }
        assert changed_rows(before, us.snapshot(conn)) == {"rule_nodes": 1}
    assert sent[60] == sent[5]


def test_a_title_longer_than_a_page_is_read_whole(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(store, "STATE_PAGE", 4)
    sections = many(11)
    run_cfr(conn, tmp_path, site({7: title_xml(7, sections)}), "backfill", day=us.DAY)
    sections["1.11"] = ("Heading 11.", "New body.")
    counts = run_cfr(conn, tmp_path, site({7: title_xml(7, sections)}, "28-Dec-2026 10:00"))
    assert (counts["nodes_unchanged"], counts["texts_unchanged"]) == (13, 10)
    assert counts["texts_changed"] == 1
    assert us.events(conn) == [("section.changed", "7 CFR 1.11")]


# --- each kind of change ----------------------------------------------------------------------


def edit(number: str, heading: str, body: str) -> Callable[[Sections], None]:
    return lambda s: s.update({number: (heading, body)})


@pytest.mark.parametrize(
    ("change", "auth", "counts", "changed", "event"),
    [
        pytest.param(
            edit("1.2", "Heading 2.", "Changed."),
            "5 U.S.C. 301",
            {"nodes_unchanged": 7, "texts_unchanged": 4, "texts_changed": 1},
            {"rule_nodes": 1, "rule_texts": 1, "rule_events": 1},
            [("section.changed", "7 CFR 1.2")],
            id="node equal, text changed",
        ),
        pytest.param(
            edit("1.2", "Another heading.", "Body 2."),
            "5 U.S.C. 301",
            {
                "nodes_unchanged": 6,
                "nodes_changed": 1,
                "texts_unchanged": 4,
                "texts_changed": 1,
            },
            {"rule_nodes": 2, "rule_texts": 1, "rule_events": 1},
            [("section.changed", "7 CFR 1.2")],
            id="heading changed",
        ),
        pytest.param(
            edit("1.6", "Heading 6.", "Body 6."),
            "5 U.S.C. 301",
            {"nodes_unchanged": 7, "nodes_added": 1, "texts_unchanged": 5, "texts_added": 1},
            # The title, its chapter, and its part count one more section.
            {"rule_codes": 1, "rule_nodes": 4, "rule_texts": 1, "rule_events": 1},
            [("section.added", "7 CFR 1.6")],
            id="new section",
        ),
        pytest.param(
            lambda s: s.pop("1.2"),
            "5 U.S.C. 301",
            {"nodes_unchanged": 6, "nodes_removed": 1, "texts_unchanged": 4},
            {"rule_codes": 1, "rule_nodes": 4},
            [],
            id="removed section",
        ),
        pytest.param(
            lambda s: None,
            "7 U.S.C. 1",
            {
                "nodes_unchanged": 7,
                "texts_unchanged": 5,
                "statute_refs_added": 1,
                "statute_refs_deleted": 1,
            },
            {"rule_nodes": 1, "rule_statute_refs": 1},
            [],
            id="authority changed",
        ),
    ],
)
def test_a_change_writes_its_rows_counts_and_events_once(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    change: Callable[[Sections], Any],
    auth: str,
    counts: dict[str, int],
    changed: dict[str, int],
    event: list[tuple[str, str]],
) -> None:
    sections = many(5)
    run_cfr(conn, tmp_path, site({7: title_xml(7, sections)}), "backfill", day=us.DAY)
    assert us.events(conn) == []
    before = us.snapshot(conn)
    change(sections)
    xml = title_xml(7, sections, auth)
    got = run_cfr(conn, tmp_path, site({7: xml}, "28-Dec-2026 10:00"))
    base = {"nodes_stamped": 1, "statute_refs_added": 0, "statute_refs_deleted": 0}
    base["walk_complete"] = 1
    events = {f"events_{type_}": 1 for type_, _ in event}
    assert got == {**base, **counts, **events}
    assert changed_rows(before, us.snapshot(conn)) == changed
    assert us.events(conn) == event

    # The same file again, under a newer stamp and then forced: only the stamp moves.
    after = us.snapshot(conn)
    again = run_cfr(conn, tmp_path, site({7: xml}, "29-Dec-2026 10:00"))
    assert changed_rows(after, us.snapshot(conn)) == {"rule_nodes": 1}
    assert again["nodes_unchanged"] == len(sections) + 2
    assert again["texts_unchanged"] == len(sections)
    after = us.snapshot(conn)
    for kind in ("live", "backfill"):
        run_cfr(conn, tmp_path, site({7: xml}, "29-Dec-2026 10:00"), kind, force=True)
        assert us.snapshot(conn) == after
    assert us.events(conn) == event


def test_a_changed_node_with_the_same_text_keeps_its_text(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    """A section that moved to another place, and one whose stored file URL is old."""
    xml = us.fixture("cfr-title-3.xml").decode()
    run_cfr(conn, tmp_path, site({3: xml.encode()}), "backfill", day=us.DAY)
    texts = us.rows(conn, "select * from core.rule_texts order by cite")
    section = re.search(r'<DIV8 N="§ 101\.8".*?</DIV8>', xml, flags=re.S)
    assert section is not None
    moved = xml.replace(section[0], "", 1)
    part = moved.index("</DIV8>", moved.index('<DIV5 N="100"')) + len("</DIV8>")
    moved = moved[:part] + section[0] + moved[part:]
    us.owner_sql(conn, "update core.rule_nodes set source_url = 'old' where cite = '3 CFR 100.1'")
    counts = run_cfr(conn, tmp_path, site({3: moved.encode()}, "28-Dec-2026 10:00"))
    # 100.1 has a new file URL, and the title node a new stamp.
    assert (counts["nodes_changed"], counts["nodes_stamped"]) == (1, 2)
    assert counts["texts_unchanged"] == 27 and "texts_changed" not in counts
    assert us.rows(conn, NODE, "3 CFR 101.8")[0][1] == "3 CFR part 100"
    assert us.rows(conn, NODE, "3 CFR 100.1")[0][4] == xml_url(3)
    assert us.rows(conn, "select * from core.rule_texts order by cite") == texts
    assert us.events(conn) == []


def test_a_section_that_comes_back_is_live_again_without_an_event(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    whole = many(5)
    short = {n: s for n, s in whole.items() if n != "1.2"}
    run_cfr(conn, tmp_path, site({7: title_xml(7, whole)}), "backfill", day=us.DAY)
    run_cfr(conn, tmp_path, site({7: title_xml(7, short)}, "27-Dec-2026 10:00"))
    assert us.rows(conn, NODE, "7 CFR 1.2")[0][3] is True
    counts = run_cfr(conn, tmp_path, site({7: title_xml(7, whole)}, "28-Dec-2026 10:00"))
    assert (counts["nodes_changed"], counts["nodes_unchanged"]) == (1, 6)
    assert counts["texts_unchanged"] == 5
    assert us.rows(conn, NODE, "7 CFR 1.2")[0][3] is False
    assert us.rows(conn, TEXTS, "7 CFR 1.2") == [("Heading 2.", "Body 2.", us.DAY)]
    assert us.events(conn) == []


def test_the_newest_text_is_the_one_compared(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    """A, B, A: the third file equals the oldest stored text, and is still a change."""
    first, second = many(2), many(2)
    second["1.2"] = ("Heading 2.", "Changed.")
    run_cfr(conn, tmp_path, site({7: title_xml(7, first)}), "backfill", day=us.DAY)
    run_cfr(
        conn,
        tmp_path,
        site({7: title_xml(7, second)}, "27-Dec-2026 10:00"),
        day=date(2026, 12, 28),
    )
    counts = run_cfr(conn, tmp_path, site({7: title_xml(7, first)}, "28-Dec-2026 10:00"))
    assert (counts["texts_changed"], counts["texts_unchanged"]) == (1, 1)
    assert [r[1] for r in us.rows(conn, TEXTS, "7 CFR 1.2")] == ["Body 2.", "Changed.", "Body 2."]
    assert us.events(conn) == [("section.changed", "7 CFR 1.2")] * 2


def test_a_section_without_a_text_gets_one(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    xml = title_xml(7, many(3))
    run_cfr(conn, tmp_path, site({7: xml}), "backfill", day=us.DAY)
    us.owner_sql(conn, "delete from core.rule_texts where cite = '7 CFR 1.2'")
    counts = run_cfr(conn, tmp_path, site({7: xml}, "28-Dec-2026 10:00"))
    assert (counts["texts_added"], counts["texts_unchanged"]) == (1, 2)
    assert us.rows(conn, TEXTS, "7 CFR 1.2") == [("Heading 2.", "Body 2.", LATER)]
    assert us.events(conn) == []


def test_title_1_and_title_10_stay_apart(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    one, ten = many(3), many(4)
    run_cfr(
        conn,
        tmp_path,
        site({1: title_xml(1, one), 10: title_xml(10, ten)}),
        "backfill",
        day=us.DAY,
    )
    stored = store.stored_state(conn, us_cfr.CODE, ["1 CFR 1.1", "1 CFR 1.9"])
    conn.commit()
    assert list(stored) == ["1 CFR 1.1"]
    ten_rows = us.rows(conn, "select * from core.rule_nodes where cite like '10 CFR%%' order by id")
    del one["1.3"]
    one["1.1"] = ("Heading 1.", "Changed.")
    client = site({1: title_xml(1, one)}, "28-Dec-2026 10:00")
    counts = run_cfr(conn, tmp_path, client)
    assert (counts["nodes_removed"], counts["texts_changed"]) == (1, 1)
    assert us.events(conn) == [("section.changed", "1 CFR 1.1")]
    assert ten_rows == us.rows(
        conn, "select * from core.rule_nodes where cite like '10 CFR%%' order by id"
    )
