"""Open States bill versions to VersionSnaps (K-47, decision 0057): the link the text job can
read, a key that survives a new import, and the order the bill page shows."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.openstates.source import OsVersion, pick_link, version_snaps
from kestrel_ingest.version_labels import other_session_url, readable_label, url_years

PDF = "https://nebraskalegislature.gov/FloorDocs/109/PDF/Intro/LB1.pdf"
HTML = "https://nebraskalegislature.gov/FloorDocs/109/Intro/LB1.htm"


def test_a_pdf_link_wins_over_html() -> None:
    assert pick_link([(HTML, "text/html"), (PDF, "application/pdf")]) == (PDF, "application/pdf")
    # A PDF the source lists with no media type is still a PDF.
    assert pick_link([(HTML, "text/html"), (PDF, "")]) == (PDF, "application/pdf")
    assert pick_link([(HTML, "text/html")]) == (HTML, "text/html")
    assert pick_link([("", "application/pdf")]) is None


def test_versions_are_keyed_by_note_and_date_and_sorted_by_date() -> None:
    snaps = version_snaps(
        [
            OsVersion(
                "Final Reading", "2025-04-01", "", (("https://x/final.pdf", "application/pdf"),)
            ),
            OsVersion("Introduced", "2025-01-08", "introduction", ((PDF, "application/pdf"),)),
            OsVersion("Slip Law", "2025-04-10", "became-law", ()),  # no link: nothing to fetch
            OsVersion("", "2025", "amendment", (("https://x/a.pdf", "application/pdf"),)),
        ]
    )
    assert [(s.source_version_key, s.version_label, s.version_date) for s in snaps] == [
        ("Introduced|2025-01-08", "Introduced", date(2025, 1, 8)),
        ("Final Reading|2025-04-01", "Final Reading", date(2025, 4, 1)),
        # A partial date is kept in the key but is not a date (rule 7); undated sorts last.
        ("|2025", "Amendment", None),
    ]
    assert snaps[0].url == PDF and snaps[0].media_type == "application/pdf"


def test_a_new_import_keeps_the_keys() -> None:
    """Open States gives every version a new random id at each import; the key ignores it."""
    one = version_snaps([OsVersion("Introduced", "2025-01-08", "", ((PDF, "application/pdf"),))])
    two = version_snaps([OsVersion("Introduced", "2025-01-08", "", ((PDF, "application/pdf"),))])
    assert one == two


def test_a_carried_version_is_kept_once_and_later_twins_get_their_url() -> None:
    """The twin whose URL sorts first keeps the bare key; each later one adds its URL."""
    carried = OsVersion("Introduced", "2025-01-08", "", ((PDF, "application/pdf"),))
    twin = OsVersion("Introduced", "2025-01-08", "", (("https://x/other.pdf", "application/pdf"),))
    assert len(version_snaps([carried, carried])) == 1
    keys = {s.url: s.source_version_key for s in version_snaps([twin, carried])}
    assert keys == {
        PDF: "Introduced|2025-01-08",  # nebraskalegislature.gov sorts before x
        "https://x/other.pdf": "Introduced|2025-01-08|https://x/other.pdf",
    }


# --- K-210 (decision 0293): file-name labels and links filed under another session -------------

FILES = json.loads(
    (Path(__file__).parent / "fixtures" / "openstates" / "version_files.json").read_text()
)


@pytest.mark.parametrize(("label", "url", "expected"), FILES["labels"])
def test_a_file_name_label_becomes_words(label: str, url: str, expected: str) -> None:
    assert readable_label(label, url) == expected


def test_west_virginia_hb_5348_of_2024_drops_the_2026_bills_version() -> None:
    case = FILES["hb5348_2024"]
    versions = [
        OsVersion(v["note"], v["date"], v["classification"], tuple(map(tuple, v["links"])))
        for v in case["versions"]
    ]
    snaps = version_snaps(versions, set(case["own_years"]), set(case["other_years"]))
    assert sorted((s.source_version_key, s.version_label) for s in snaps) == [
        ("Enrolled Version|", "Enrolled Version"),
        ("Introduced Version|", "Introduced Version"),
        # The key keeps the note, so the stored row is renamed, not replaced.
        (
            "hb5348 s gov amt _1 2-29 adopted.htm|",
            "Senate GOV committee amendment 1, adopted Feb 29",
        ),
    ]
    assert all("2026_SESSIONS" not in s.url for s in snaps)
    # Without the session years nothing is dropped: the 2026 link is a twin keyed by its URL.
    assert len(version_snaps(versions)) == 4


@pytest.mark.parametrize(("url", "own", "others"), FILES["kept"])
def test_a_link_under_an_earlier_or_unknown_year_is_kept(
    url: str, own: list[int], others: list[int]
) -> None:
    assert not other_session_url(url, own, others)


def test_folder_years() -> None:
    wv = "https://www.wvlegislature.gov/Bill_Text_HTML/2026_SESSIONS/RS/bills/hb5348 intr.pdf"
    assert url_years(wv) == {2026}
    assert other_session_url(wv, {2024}, {2025, 2026})
    assert url_years("http://x/cf_pdf/2023-24 COMMITTEE AMENDMENTS/House/a.PDF") == {2023, 2024}
    assert url_years("https://data.capitol.hawaii.gov/sessions/session2026/bills/a.PDF") == {2026}
    assert url_years("http://x/documents/20241E/pdf/SB/2001-2099/a.pdf") == set()
    assert url_years("https://x/anejos/141027/20220419-18.pdf") == set()
