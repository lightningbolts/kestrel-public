"""K-589: U.S. Code cite lists never backtrack exponentially (decision 0618).

A long list of section numbers that was not followed by "of title" made `_SECTIONS_OF_TITLE`
retry every way to split the separators' spaces and the digit runs. One real 204 KB section took
11 s, and a statutes links run sat at full CPU on one batch for over an hour.
"""

import time

from kestrel_ingest.statutes import us_links
from kestrel_ingest.statutes.us_links import links_in


def _elapsed(fn) -> float:
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start


def test_long_list_without_title_is_linear() -> None:
    for sep in (", ", " and ", ", and "):
        text = ("sections " + sep.join(str(1000 + i) for i in range(400)) + " of the Act. ") * 20
        assert _elapsed(lambda t=text: list(us_links._SECTIONS_OF_TITLE.finditer(t))) < 1.0


def test_long_list_with_parens_without_title_is_linear() -> None:
    text = ("sections " + ", ".join(f"{1000 + i}(a)(1)" for i in range(400)) + " of the Act. ") * 20
    assert _elapsed(lambda: list(links_in(text))) < 2.0


def test_lists_still_resolve() -> None:
    assert list(
        links_in(
            "Sections 601, 602, and 603 of title 5, United States Code, are amended by striking x."
        )
    ) == [
        ("5 U.S.C. 601", "amends"),
        ("5 U.S.C. 602", "amends"),
        ("5 U.S.C. 603", "amends"),
    ]
    assert list(links_in("Section 1395w-4(b)(2) of title 42, United States Code, is amended.")) == [
        ("42 U.S.C. 1395w-4", "amends"),
    ]
    assert list(links_in("Sections 101 through 103 of title 10 are repealed.")) == [
        ("10 U.S.C. 101", "repeals"),
        ("10 U.S.C. 103", "repeals"),
    ]
