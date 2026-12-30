"""K-683: Illinois chapter links with spaces in their query become valid request URLs.

On 2026-12-09 the ILCS plan failed at its first chapter: the chapter page writes
`Acts?ChapterID=2&ChapterNumber=5&Chapter=GENERAL PROVISIONS&MajorTopic=GOVERNMENT`, and a
request line cannot carry the raw spaces. No network: the anchor is the live page's shape.
"""

from __future__ import annotations

from kestrel_ingest.statutes.states import il

PAGE = (
    '<a href="/Legislation/ILCS/Acts?ChapterID=2&amp;ChapterNumber=5&amp;'
    'Chapter=GENERAL PROVISIONS&amp;MajorTopic=GOVERNMENT">5 ILCS GENERAL PROVISIONS</a>'
)


def test_a_chapter_link_with_spaces_is_encoded() -> None:
    links = il._chapter_links(PAGE)
    assert links == {
        "2": "https://www.ilga.gov/Legislation/ILCS/Acts?ChapterID=2&ChapterNumber=5"
        "&Chapter=GENERAL%20PROVISIONS&MajorTopic=GOVERNMENT"
    }
