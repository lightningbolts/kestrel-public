"""K-984: Utah Code words that follow a marker element are part of the section's text."""

from pathlib import Path

from kestrel_ingest.statutes.states import FetchUnit
from kestrel_ingest.statutes.states.ut import CODE

TITLE = Path(__file__).parent / "fixtures" / "k657_ut" / "title34A.xml"
URL = "https://le.utah.gov/xcode/Title34A/C34A_1800010118000101.xml"


def _bodies(payload: bytes) -> dict[str, str]:
    return {s.cite: s.body for s in CODE.parse(FetchUnit(url=URL, kind="title"), payload).sections}


def test_the_words_that_open_a_list_are_kept_first() -> None:
    body = _bodies(TITLE.read_bytes())["Utah Code § 34A-1-102"]
    assert body.startswith("Unless otherwise specified, as used in this title:\n")
    assert body.count("Unless otherwise specified") == 1


def test_a_one_paragraph_section_has_its_text() -> None:
    payload = (
        b'<title number="4"><catchline>Agriculture</catchline><chapter number="4-1">'
        b'<catchline>General</catchline><section number="4-1-103"><histories>'
        b"<history>1979</history></histories><catchline>Law applicable.</catchline>"
        b"<tab/>The principles of law and equity supplement this title.</section></chapter></title>"
    )
    assert _bodies(payload) == {
        "Utah Code § 4-1-103": "The principles of law and equity supplement this title."
    }
