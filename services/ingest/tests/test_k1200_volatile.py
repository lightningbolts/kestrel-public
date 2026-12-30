"""K-1200 (decision 0975): per-source noise patterns and the digest without them.

Each source's pattern is tested both ways on a page recorded from the source: the page with only
its noise values changed has the same digest; a one-character change in real content has another,
including a change right beside the noise value.
"""

from __future__ import annotations

import gzip
import hashlib
import re
from pathlib import Path

import pytest
from kestrel_ingest.pipeline import volatile

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def read(path: str) -> bytes:
    body = (FIXTURES / path).read_bytes()
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


# (source, page, the noise as a regex whose group 1 is the value, a fresh value for it)
CASES = [
    ("id-legislature-hearings", read("id_legislature_hearings/committee-2026-HJUD.gz"),
     rb"style\.css\?ver=(\d{10})'", b"1796600000"),
    ("id-legislature-hearings", read("id_legislature_hearings/committee-2026-HJUD.gz"),
     rb'search\.js\?ver=(\d{10})"', b"1796600001"),
    ("fl-flhouse-hearings", read("fl_flhouse_hearings/house-notice-15112.html"),
     rb'name="__VIEWSTATE" id="__VIEWSTATE" value="([^"]+)"', b"QUJDREVGRw=="),
    ("fl-flhouse-hearings", read("fl_flhouse_hearings/senate-AG-2026-6784.html"),
     rb'name="__RequestVerificationToken" type="hidden" value="([^"]+)"', b"zz-TOKEN_9"),
    ("co-leg-hearings", read("co_leg_hearings/agenda-jbc-2026-12-07.html.gz"),
     rb'<meta name="csrf-token" content="([^"]+)"', b"Fresh-Token_1"),
    ("ar-arkleg-hearings", read("ar_arkleg_hearings/schedule-2025-02-17_2025-02-21.gz"),
     rb'<meta http-equiv="expires" content="([^"]+)"', b"Mon, 07 Dec 2026 11:12:13 GMT"),
    ("ar-arkleg-hearings", read("ar_arkleg_hearings/schedule-2025-02-17_2025-02-21.gz"),
     rb'name="__RequestVerificationToken" type="hidden" value="([^"]+)"', b"CfDJ8new"),
    ("ny-nysenate-hearings", read("ny_nysenate_hearings/calendar-one.html"),
     rb'\.css\?v=(\d+)"', b"123456789"),
    ("wi-legis-hearings", read("wi_legis_hearings/week-2026-01-05.html.gz"),
     rb'<meta name="server" content="([^"]+)"', b"VPRO-WWW-09"),
]  # fmt: skip


def replace_all(page: bytes, noise: bytes, value: bytes) -> bytes:
    """The page with every value the noise regex finds replaced."""

    def swap(m: re.Match[bytes]) -> bytes:
        whole = m.group(0)
        return whole[: m.start(1) - m.start(0)] + value + whole[m.end(1) - m.start(0) :]

    out, n = re.subn(noise, swap, page)
    assert n, "the recorded page carries this noise"
    return out


def ids() -> list[str]:
    return [f"{c[0]}:{i}" for i, c in enumerate(CASES)]


@pytest.mark.parametrize(("source", "page", "noise", "value"), CASES, ids=ids())
def test_noise_alone_is_the_same_page(source: str, page: bytes, noise: bytes, value: bytes) -> None:
    other = replace_all(page, noise, value)
    assert other != page
    assert volatile.digest(source, other) == volatile.digest(source, page)
    assert volatile.unchanged(source, other, volatile.digest(source, page))


@pytest.mark.parametrize(("source", "page", "noise", "value"), CASES, ids=ids())
def test_a_real_change_is_another_page(
    source: str, page: bytes, noise: bytes, value: bytes
) -> None:
    """One character of content changed far from the noise, and right beside it (the character
    just before and just after the noise value)."""
    held = volatile.digest(source, page)
    # Far: the last letter or digit of the page body.
    last = max(i for i, c in enumerate(page) if chr(c).isalnum())
    far = page[:last] + (b"X" if page[last : last + 1] != b"X" else b"Y") + page[last + 1 :]
    assert volatile.digest(source, far) != held
    m = re.search(noise, page)
    assert m is not None
    for at in (m.start(1) - 1, m.end(1)):
        flipped = b"Q" if page[at : at + 1] != b"Q" else b"R"
        beside = page[:at] + flipped + page[at + 1 :]
        assert volatile.digest(source, beside) != held, f"change at {at} was hidden"
        assert not volatile.unchanged(source, beside, held)


def test_noise_plus_a_real_change_is_another_page() -> None:
    source, page, noise, value = CASES[2]
    other = replace_all(page, noise, value).replace(b"</title>", b"!</title>", 1)
    assert volatile.digest(source, other) != volatile.digest(source, page)


def test_a_page_without_noise_has_its_plain_sha256() -> None:
    body = b"<html>no noise here</html>"
    assert volatile.digest("id-legislature-hearings", body) == hashlib.sha256(body).hexdigest()
    assert volatile.digest("no-such-source", body) == hashlib.sha256(body).hexdigest()


def test_a_cursor_holding_the_plain_sha256_still_matches() -> None:
    """A cursor written before decision 0972 holds `sha256.hex()`: the same bytes are unchanged."""
    _, page, _, _ = CASES[0]
    assert volatile.unchanged("id-legislature-hearings", page, hashlib.sha256(page).hexdigest())
    assert not volatile.unchanged("id-legislature-hearings", page, None)


def test_plugin_versions_are_content() -> None:
    """Narrow patterns: a plugin's release number stays in."""
    _, idaho, _, _ = CASES[0]
    bumped = idaho.replace(b"?ver=5.9.40", b"?ver=5.9.41", 1)
    assert bumped != idaho
    assert volatile.digest("id-legislature-hearings", bumped) != volatile.digest(
        "id-legislature-hearings", idaho
    )


def test_every_pattern_has_one_group() -> None:
    for patterns in volatile.NOISE.values():
        for noise in patterns:
            assert noise.pattern.groups == 1, noise.name


PAIRS = [
    ("id-legislature-hearings", "idaho-HJUD"),
    ("fl-flhouse-hearings", "florida-senate-AG"),
    ("fl-flhouse-hearings", "florida-house-notice"),
    ("ny-nysenate-hearings", "ny-assembly"),
    ("wi-legis-hearings", "wisconsin-week"),
    ("co-leg-hearings", "colorado-schedule"),
    ("ar-arkleg-hearings", "arkansas-meetings"),
]


@pytest.mark.parametrize(("source", "name"), PAIRS)
def test_one_real_page_fetched_twice_is_one_page(source: str, name: str) -> None:
    """Two answers of the live page, recorded about a minute apart on 2026-12-27."""
    a, b = (read(f"k1200_pairs/{name}.{x}.gz") for x in "ab")
    assert a != b
    assert volatile.digest(source, a) == volatile.digest(source, b)
