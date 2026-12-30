"""K-593: the Code Reviser's fixed-width folder and file names, as its server lists them.

A lettered title fills the space before the dot and a three-digit chapter the space after it;
the walk used to skip both, so 3,200 cited RCW sections had no page and no bill link showed.
"""

from urllib.parse import unquote

import pytest
from kestrel_ingest.statutes import wa_rcw


def _name(href_part: str) -> str:
    """The walk's own name rule: '%20' decoded, runs of spaces collapsed, '.htm' dropped."""
    name = " ".join(unquote(href_part).split())
    return name[:-4].rstrip() if name.lower().endswith(".htm") else name


@pytest.mark.parametrize(
    ("href_part", "level", "cite", "parent"),
    [
        # Recorded from https://lawfilesext.leg.wa.gov/law/RCW/ listings, 2026-12-06.
        ("RCW%20%20%209A%20TITLE", "title", "RCW 9A", None),
        ("RCW%20%20%209A.%2004%20%20CHAPTER", "chapter", "RCW 9A.04", "RCW 9A"),
        ("RCW%20%20%209A.%2004%20.010.htm", "section", "RCW 9A.04.010", "RCW 9A.04"),
        ("RCW%20%2010%20.101%20%20CHAPTER", "chapter", "RCW 10.101", "RCW 10"),
        ("RCW%20%2010%20.101%20.020.htm", "section", "RCW 10.101.020", "RCW 10.101"),
        ("RCW%20%2049%20.%2046%20%20CHAPTER", "chapter", "RCW 49.46", "RCW 49"),
        ("RCW%20%2049%20.%2046%20.020.htm", "section", "RCW 49.46.020", "RCW 49.46"),
        ("RCW%20%2028B.101%20%20CHAPTER", "chapter", "RCW 28B.101", "RCW 28B"),
    ],
)
def test_fixed_width_names_read_as_nodes(
    href_part: str, level: str, cite: str, parent: str | None
) -> None:
    node = wa_rcw.node_for(_name(href_part))
    assert node is not None
    assert (node.level, node.cite, node.parent_cite) == (level, cite, parent)


def test_lettered_titles_sort_after_their_number() -> None:
    nine = wa_rcw.node_for(_name("RCW%20%20%209%20.%2004%20%20CHAPTER"))
    nine_a = wa_rcw.node_for(_name("RCW%20%20%209A.%2004%20%20CHAPTER"))
    ten = wa_rcw.node_for(_name("RCW%20%2010%20.101%20%20CHAPTER"))
    assert nine and nine_a and ten
    assert nine.sort_key < nine_a.sort_key < ten.sort_key


@pytest.mark.parametrize(
    "href_part", ["RCW%20%20%207%20.%2016%20.029999.htm", "RCW%20%2010%20.%2077%20.000999.htm"]
)
def test_subchapter_heading_files_are_not_sections(href_part: str) -> None:
    assert wa_rcw.node_for(_name(href_part)) is None


def test_long_real_section_numbers_still_read() -> None:
    node = wa_rcw.node_for("RCW 82 . 04 .2602")
    assert node is not None and node.cite == "RCW 82.04.2602"
