"""K-662: California, New York, Indiana, and Alabama state codes.

Kansas is recorded as a skip in decision 0671: both the Revisor's site and the Legislature's site
answer 403 (Cloudflare or an outright refusal), so no real fixture can be read. The parsers below
replay recorded files; no test calls a live source (rule 14). The database test runs as
kestrel_normalizer inside a transaction that is rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.states import (
    FetchUnit,
    al,
    ca,
    get_state,
    in_,
    ny,
    prepare_unit,
    registry,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(directory: str, name: str) -> bytes:
    return (FIXTURES / directory / name).read_bytes()


class _Files:
    """A client that answers every GET with one recorded file."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def get(self, url: str) -> RawObject:
        return RawObject(1, url, b"", self.payload)


# --- California --------------------------------------------------------------------------------


def _ca_unit() -> FetchUnit:
    units = ca.CODE.plan(_Files(fixture("k662_ca", "directory.html")))
    assert len(units) == 1
    return units[0]


def test_california_plan_names_the_newest_pubinfo_zip_and_its_stamp() -> None:
    unit = _ca_unit()
    assert unit.url == "https://downloads.leginfo.legislature.ca.gov/pubinfo_2027.zip"
    assert unit.group == "Cal. Code"
    assert unit.stamp == "2026-12-06 21:22"
    assert unit.kind == "zip"


def test_california_parses_the_trimmed_bulk_zip() -> None:
    parsed = ca.CODE.parse(_ca_unit(), fixture("k662_ca", "pubinfo.zip"))
    assert len(parsed.sections) == 6
    assert len(parsed.nodes) == 1 + 4 + 6
    section = next(s for s in parsed.sections if s.cite == "Cal. Lab. Code § 1102.5")
    assert section.title == "1102.5."
    assert section.body.startswith(
        "(a) An employer, or any person acting on behalf of the employer, shall not make"
    )
    node = next(n for n in parsed.nodes if n.cite == "Cal. Lab. Code § 1102.5")
    assert node.parent_cite == "Cal. Lab. Code"
    assert node.level == "section"


def test_california_bill_text_names_its_codes() -> None:
    found = ca.CODE.cites_in_text(
        "Section 1102.5 of the Labor Code; Section 51 of the Civil Code; "
        "Labor Code section 1101; Cal. Lab. Code § 1102.5; "
        "N.Y. Lab. Law § 296; Ala. Code § 25-5-1"
    )
    assert found == {
        "Cal. Lab. Code § 1102.5",
        "Cal. Civ. Code § 51",
        "Cal. Lab. Code § 1101",
    }


# --- New York ----------------------------------------------------------------------------------


def _ny_unit(law: str) -> FetchUnit:
    return FetchUnit(
        url=f"https://legislation.nysenate.gov/api/3/laws/{law}?full=true",
        kind="law",
        group=f"N.Y. {law} Law",
    )


def test_new_york_plan_lists_every_law_and_keeps_the_key_out_of_the_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEW_YORK_API_KEY", "test-key")
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", "/nonexistent")
    units = ny.CODE.plan(_Files(fixture("k662_ny", "laws.json")))
    assert len(units) == 137
    assert all("key=" not in unit.url for unit in units)
    lab = next(unit for unit in units if "/LAB?" in unit.url)
    assert lab.url == "https://legislation.nysenate.gov/api/3/laws/LAB?full=true"
    request_url, _ = ny.CODE.prepare(lab)
    assert "key=test-key" in request_url
    assert lab.url == "https://legislation.nysenate.gov/api/3/laws/LAB?full=true"
    assert prepare_unit(ny.CODE, lab)[0] == request_url


def test_new_york_skips_without_the_key(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.delenv("NEW_YORK_API_KEY", raising=False)
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", "/nonexistent")
    assert ny.CODE.plan(_Files(fixture("k662_ny", "laws.json"))) == []
    assert "NEW_YORK_API_KEY" in capsys.readouterr().err


def test_new_york_parses_a_whole_law() -> None:
    parsed = ny.CODE.parse(_ny_unit("CVR"), fixture("k662_ny", "law-CVR-full.json"))
    assert len(parsed.sections) == 138
    assert len(parsed.nodes) == 1 + 17 + 138
    section = next(s for s in parsed.sections if s.cite == "N.Y. Civ. Rights Law § 40-C")
    assert section.title == "Discrimination"
    assert section.body.startswith(
        "1. All persons within the jurisdiction of this state shall be entitled"
    )
    node = next(n for n in parsed.nodes if n.cite == "N.Y. Civ. Rights Law § 40-C")
    assert node.parent_cite == "N.Y. Civ. Rights Law art. 4"


def test_new_york_parses_a_second_law_for_the_counts() -> None:
    parsed = ny.CODE.parse(_ny_unit("GCN"), fixture("k662_ny", "law-GCN-full.json"))
    assert len(parsed.sections) == 97
    assert len(parsed.nodes) == 1 + 9 + 97
    section = next(s for s in parsed.sections if s.cite == "N.Y. Gen. Constr. Law § 10")
    assert section.title == "Acknowledge and acknowledgment"
    assert section.body.startswith("The terms acknowledge and")


def test_new_york_bill_text_names_its_laws() -> None:
    found = ny.CODE.cites_in_text(
        "section 296 of the labor law; Sections 296 and 297 of the labor law; "
        "Executive Law section 170; N.Y. Civ. Rights Law § 40-c; "
        "section 10 of the general construction law; Cal. Lab. Code § 1102.5"
    )
    assert found == {
        "N.Y. Lab. Law § 296",
        "N.Y. Lab. Law § 297",
        "N.Y. Exec. Law § 170",
        "N.Y. Civ. Rights Law § 40-C",
        "N.Y. Gen. Constr. Law § 10",
    }


# --- Indiana -----------------------------------------------------------------------------------


def _in_unit() -> FetchUnit:
    units = in_.CODE.plan(None)
    assert len(units) == 36
    return next(unit for unit in units if unit.url.endswith("Title_22.html"))


def test_indiana_plan_names_one_html_file_per_title() -> None:
    units = in_.CODE.plan(None)
    year = in_.edition_year()
    assert units[0].url == f"https://iga.in.gov/ic/{year}/Title_1.html"
    assert units[-1].url == f"https://iga.in.gov/ic/{year}/Title_36.html"
    assert dict(units[0].headers)["Referer"] == f"https://iga.in.gov/laws/{year}/ic/titles/1"
    assert dict(units[0].headers)["Origin"] == "https://iga.in.gov"


def test_indiana_parses_one_title() -> None:
    parsed = in_.CODE.parse(_in_unit(), fixture("k662_in", "Title_22.html"))
    assert len(parsed.sections) == 4
    assert len(parsed.nodes) == 1 + 1 + 1 + 4
    section = next(s for s in parsed.sections if s.cite == "Ind. Code § 22-1-1-2")
    assert section.title == "Commissioner of labor; bonds; oath"
    assert section.body.startswith(
        "Sec. 2. (a) The commissioner of labor shall be appointed by the governor"
    )
    node = next(n for n in parsed.nodes if n.cite == "Ind. Code § 22-1-1-2")
    assert node.parent_cite == "Ind. Code ch. 22-1-1"


def test_indiana_bill_text_writes_ic() -> None:
    found = in_.CODE.cites_in_text(
        "IC 22-9-1-2; Section 22-9-1-2 of the Indiana Code; Ind. Code § 22-9-1-2; "
        "Section 22-9-1-2, IC; N.Y. Lab. Law § 296; Cal. Lab. Code § 1102.5"
    )
    assert found == {"Ind. Code § 22-9-1-2"}


# --- Alabama -----------------------------------------------------------------------------------


def test_alabama_plan_walks_the_pages() -> None:
    units = al.CODE.plan(None)
    assert len(units) == 120
    assert units[0].url == "https://alaleg.gov/api/code-of-alabama?page=1"
    assert units[-1].url == "https://alaleg.gov/api/code-of-alabama?page=120"


def test_alabama_parses_one_page() -> None:
    parsed = al.CODE.parse(al.CODE.plan(None)[0], fixture("k662_al", "page1.json"))
    assert len(parsed.sections) == 3
    assert len(parsed.nodes) == 1 + 1 + 3
    section = next(s for s in parsed.sections if s.cite == "Ala. Code § 1-1-2")
    assert section.title == "Tenses; Gender; Singular and Plural; Joint Authority."
    assert section.body.startswith(
        "Words used in this Code in the past or present tense include the future"
    )
    node = next(n for n in parsed.nodes if n.cite == "Ala. Code § 1-1-2")
    assert node.parent_cite == "Ala. Code tit. 1, ch. 1"


def test_alabama_bill_text_names_the_1975_code() -> None:
    found = al.CODE.cites_in_text(
        "Section 25-5-1, Code of Alabama 1975; Ala. Code § 25-5-1; "
        "Section 25-5-1 of the Code of Alabama; Code of Alabama 1975, § 25-5-1; "
        "N.Y. Lab. Law § 296; Cal. Lab. Code § 1102.5"
    )
    assert found == {"Ala. Code § 25-5-1"}


# --- registry and the store --------------------------------------------------------------------


def test_the_registry_finds_every_built_state_and_none_for_an_unbuilt_one() -> None:
    assert get_state("ca") is ca.CODE
    assert get_state("ny") is ny.CODE
    assert get_state("in") is in_.CODE
    assert get_state("al") is al.CODE
    assert get_state("oh") is None  # Ohio: robots.txt disallows every path (decision 0661)
    assert registry()["ca"].jurisdiction_id.endswith("/state:ca/government")


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def _twice(conn: Any, code: Any, unit: FetchUnit, payload: bytes) -> None:
    ensure_state(conn, code.abbr)
    run = Run(conn, code.source, "live", code.jurisdiction_id, commit_every=None)
    parsed = code.parse(unit, payload)
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    sections = [(section, unit.url, None) for section in parsed.sections]
    store.upsert_nodes_batch(conn, code.jurisdiction_id, nodes, run.id)
    first, _ = store.record_statutes_batch(conn, code.jurisdiction_id, sections, run.id)
    assert first == {"added": len(parsed.sections), "changed": 0, "unchanged": 0}
    second, touched = store.record_statutes_batch(conn, code.jurisdiction_id, sections, run.id)
    assert second == {"added": 0, "changed": 0, "unchanged": len(parsed.sections)}
    assert touched == set()
    cur = conn.cursor()
    cur.execute(
        "select count(*) from core.statutes where jurisdiction_id = %s", (code.jurisdiction_id,)
    )
    assert cur.fetchone()[0] == len(parsed.sections)


def test_the_same_fixture_twice_writes_no_new_statutes(conn: Any) -> None:
    _twice(conn, ca.CODE, _ca_unit(), fixture("k662_ca", "pubinfo.zip"))
    _twice(
        conn,
        ny.CODE,
        _ny_unit("CVR"),
        fixture("k662_ny", "law-CVR-full.json"),
    )
    _twice(conn, in_.CODE, _in_unit(), fixture("k662_in", "Title_22.html"))
    _twice(conn, al.CODE, al.CODE.plan(None)[0], fixture("k662_al", "page1.json"))
