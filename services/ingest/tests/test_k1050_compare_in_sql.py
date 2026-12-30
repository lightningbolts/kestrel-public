"""K-1050: two whole-source reads become comparisons in the database, with the same decisions.

* The listings text job (`text.listings`) read every URL a state remembers
  (`select path, marker from ingest.bulk_text_files where source = %s`) each run. It now asks the
  database for the remembered folders, the remembered URLs whose listed file changed, and writes
  only the markers that changed.
* The Kansas, Maine and South Dakota runs read every stored content_hash of their source once a
  run. They now send the keys and hashes in hand and get back only the keys whose stored hash
  differs (`pipeline.stored_hashes.read_stored`).

Each test runs the old code (copied verbatim below) and the new code on the same rows and checks
the results are the same. Nothing calls a live source.
"""

from __future__ import annotations

import dataclasses
import hashlib
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.pipeline.stored_hashes import read_stored
from kestrel_ingest.text import bulk, listings
from kestrel_ingest.text.listings import Listed, Version, folder_of, key, marker
from wa_wslws import conftest as wa_db


@pytest.fixture
def scratch() -> Iterator[str]:
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        wa_db.scratch_dbs.release(name)


@pytest.fixture
def conn(scratch: str) -> Iterator[Any]:
    """The normalizer, the jobs' own role."""
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def admin(scratch: str) -> Iterator[Any]:
    """The local superuser: seeds bill_source_ids rows without their bills."""
    c = pg8000.dbapi.connect(host=wa_db.HOST, database=scratch, user="kestrel", password="kestrel")
    c.autocommit = True
    try:
        yield c
    finally:
        c.close()


class Counting:
    """A connection that counts the rows the database sends back."""

    def __init__(self, conn: Any) -> None:
        self.conn, self.rows = conn, 0

    def cursor(self) -> Any:
        outer, cur = self, self.conn.cursor()

        class Cur:
            def execute(self, sql: str, params: Any = ()) -> None:
                cur.execute(sql, params)

            def fetchall(self) -> list[Any]:
                rows = list(cur.fetchall())
                outer.rows += len(rows)
                return rows

            @property
            def rowcount(self) -> int:
                return int(cur.rowcount)

        return Cur()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()


# --- 1. text.listings -------------------------------------------------------------------------

WA = listings.STATES["wa"]
OLD_STATE = dataclasses.replace(WA, code="zold")  # adapter 'bulk-text-zold'
NEW_STATE = dataclasses.replace(WA, code="znew")
HOST = "https://lawfilesext.leg.wa.gov"
T = datetime(2026, 3, 1, 10, 30, tzinfo=UTC)
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)


def _listed(path: str, size: int = 100) -> Listed:
    return Listed(path, T, size)


# Remembered URLs, with the listing each sees: same marker, another marker, not listed,
# remembered '' (not handled), and URLs SQL cannot decode (Python decodes those).
_SAME = f"{HOST}/biennium/2025-26/Pdf/Bills/House Bills/1000.pdf"
_SAME20 = f"{HOST}/biennium/2025-26/Pdf/Bills/Senate%20Bills/5000.pdf"
_UPPER = f"{HOST}/Biennium/2025-26/Htm/Bills/House Bills/1001.HTM"
_CHANGED = f"{HOST}/biennium/2025-26/Pdf/Bills/House Bills/1002.pdf"
_BLANK = f"{HOST}/biennium/2025-26/Pdf/Bills/House Bills/1003.pdf"
_UNLISTED = f"{HOST}/biennium/2023-24/Pdf/Bills/House Bills/1004.pdf"
_PCT = f"{HOST}/biennium/2025-26/Pdf/Bills/House%2FBills/1005.pdf"  # %2F decodes to '/'
_PCT25 = f"{HOST}/biennium/2025-26/Pdf/Bills/A%2520B/1006.pdf"
_PAREN = f"{HOST}/biennium/2025-26/Pdf/Bills/A%28B%29/1007.pdf"
_UNICODE = f"{HOST}/biennium/2025-26/Pdf/Bills/Résumé/1008.pdf"
_QUERY = f"{HOST}/biennium/2025-26/Pdf/Bills/get?id=1009/x.pdf"
_FRAGMENT = f"{HOST}/biennium/2025-26/Pdf/Bills/1010.pdf#page=2"
_TRAILING = f"{HOST}/biennium/2025-26/Pdf/Bills/1011.pdf "
_PLAIN = "/biennium/2025-26/Pdf/Bills/House Bills/1012.pdf"
_PORT = "HTTP://data.capitol.hawaii.gov:443/sessions/session2026/bills/HB1013_.HTM"
_LOWER_HEX = f"{HOST}/biennium/2025-26/Pdf/Bills/House%2fBills/1014.pdf"

REMEMBERED = {
    _SAME: marker(_listed("x")),
    _SAME20: marker(_listed("x")),
    _UPPER: marker(_listed("x")),
    _CHANGED: marker(_listed("x", 99)),
    _BLANK: "",
    _UNLISTED: marker(_listed("x")),
    _PCT: marker(_listed("x", 1)),
    _PCT25: marker(_listed("x", 1)),
    _PAREN: marker(_listed("x")),
    _UNICODE: marker(_listed("x", 1)),
    _QUERY: marker(_listed("x", 1)),
    _FRAGMENT: marker(_listed("x", 1)),
    _TRAILING: marker(_listed("x", 1)),
    _PLAIN: marker(_listed("x", 1)),
    _PORT: marker(_listed("x", 1)),
    _LOWER_HEX: marker(_listed("x")),
}

# The listing: each file under its listed path (percent-encoded, in the server's case).
LISTING = [
    _listed("/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/Senate%20Bills/5000.pdf"),
    _listed("/biennium/2025-26/htm/bills/house%20bills/1001.htm"),
    _listed("/biennium/2025-26/Pdf/Bills/House%20Bills/1002.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/House%20Bills/1003.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/House/Bills/1005.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/A%2520B/1006.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/A(B)/1007.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/R%C3%A9sum%C3%A9/1008.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/get"),
    _listed("/biennium/2025-26/Pdf/Bills/1010.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/1011.pdf "),
    _listed("/biennium/2025-26/Pdf/Bills/House Bills/1012.pdf"),
    _listed("/sessions/session2026/bills/HB1013_.HTM"),
    _listed("/biennium/2025-26/Pdf/Bills/House/Bills/1014.pdf"),
    _listed("/biennium/2025-26/Pdf/Bills/House%20Bills/9999.pdf"),  # remembered by no URL
]


def _files(listing: list[Listed]) -> dict[str, Listed]:
    # As list_state builds it: a later spelling of the same key wins (a duplicate in the listing).
    return {key(f.path): f for f in listing}


def _seed(conn: Any, source: str, remembered: dict[str, str]) -> None:
    cur = conn.cursor()
    for path, m in remembered.items():
        cur.execute(
            "insert into ingest.bulk_text_files (source, path, marker, seen_at)"
            " values (%s, %s, %s, %s)",
            (source, path, m, LONG_AGO),
        )
    conn.commit()


def _table(conn: Any, source: str) -> dict[str, tuple[str, bool]]:
    """path -> (marker, written this run)."""
    cur = conn.cursor()
    cur.execute(
        "select path, marker, seen_at > %s from ingest.bulk_text_files where source = %s",
        (LONG_AGO, source),
    )
    out = {str(p): (str(m), bool(w)) for p, m, w in cur.fetchall()}
    conn.commit()
    return out


# The old code, verbatim (K-706 to K-1049) ------------------------------------------------------


def old_read(conn: Any, source: str) -> dict[str, str]:
    """The old whole-source read (`bulk.seen(conn, source, "")`, iterated)."""
    return dict(bulk.seen(conn, source, "").items())


def old_folders(remembered: dict[str, str], vs: list[Version]) -> dict[str, str]:
    return {folder_of(u).lower(): folder_of(u) for u in [*remembered, *(v.url for v in vs)]}


def old_want(vs: list[Version], files: dict[str, Listed], remembered: dict[str, str]) -> list[str]:
    have = {v.url for v in vs}
    want = []
    for url, seen in remembered.items():
        f = files.get(key(url))
        if url not in have and f is not None and marker(f) != seen:
            want.append(url)
    return want


def old_remember(
    conn: Any,
    state: listings.State,
    vs: list[Version],
    files: dict[str, Listed],
    jobs: dict[str, str],
    todo: list[Any],
    done: set[str],
    remembered: dict[str, str],
) -> None:
    held = {key(v.url) for v in vs if jobs.get(v.id) == "running"}
    left = {v.id for f in todo for v in f.group} - done
    marks: dict[str, str] = {}
    for v in vs:
        k = key(v.url)
        m = "" if k not in files or k in held or v.id in left else marker(files[k])
        marks[v.url] = "" if marks.get(v.url) == "" else m
    new = {u: m for u, m in marks.items() if remembered.get(u) != m}
    paths = sorted(new)
    for i in range(0, len(paths), listings.CHUNK):
        bulk.remember(conn, state.adapter, {p: new[p] for p in paths[i : i + listings.CHUNK]})


# -----------------------------------------------------------------------------------------------


def _version(n: int, url: str) -> Version:
    return Version(f"v{n}", f"b{n}", url, True, None)


VS = [
    _version(1, _SAME),
    _version(2, _CHANGED),
    _version(3, f"{HOST}/biennium/2025-26/Pdf/Bills/House%20Bills/9999.pdf"),  # not remembered
    _version(4, f"{HOST}/biennium/2025-26/Pdf/Bills/House Bills/7777.pdf"),  # not listed
    _version(5, _UPPER),
    _version(6, _BLANK),
    _version(7, _PCT),
]


@pytest.mark.parametrize(
    "remembered",
    [REMEMBERED, {}, {_SAME: REMEMBERED[_SAME]}, {u: "" for u in REMEMBERED}],
    ids=["mixed", "none", "one", "all-blank"],
)
@pytest.mark.parametrize(
    "listing", [LISTING, [], LISTING + LISTING[:3]], ids=["listing", "empty", "duplicates"]
)
def test_folders_and_changed_urls_match_the_old_read(
    conn: Any,
    admin: Any,
    monkeypatch: pytest.MonkeyPatch,
    remembered: dict[str, str],
    listing: list[Listed],
) -> None:
    # `_changed` forgets a wanted URL no version has with a delete, before and after K-1050. No
    # role is granted delete on ingest.bulk_text_files (k248_bulk_text_files), so this scratch
    # copy grants it to let the comparison reach that step; the missing grant is reported in
    # K-1050's pull request, not changed here.
    admin.cursor().execute("grant delete on ingest.bulk_text_files to kestrel_normalizer")
    _seed(conn, NEW_STATE.adapter, remembered)
    _seed(conn, "another-source", {_CHANGED: "", _PCT: "x"})
    files = _files(listing)
    vs = VS[:2]  # _SAME and _CHANGED are read anyway: not wanted again
    old = old_read(conn, NEW_STATE.adapter)
    assert old == remembered

    folders = listings.remembered_folders(conn, NEW_STATE)
    assert bool(folders) == bool(old)  # `since` is read when any URL is remembered
    # One row a folder, and one a URL SQL cannot decode (Python takes its folder).
    assert set(folders) == {folder_of(u) for u in old}
    assert len(folders) < len(old) or len(old) <= 1
    new = {f.lower(): f for f in [*folders, *(folder_of(v.url) for v in vs)]}
    assert new == old_folders(old, vs)

    asked: list[str] = []
    monkeypatch.setattr(listings, "versions_at", lambda _c, _s, urls: asked.extend(urls) or [])
    sent = Counting(conn)
    listings._changed(sent, NEW_STATE, vs, files)
    want = old_want(vs, files, old)
    assert sorted(asked) == sorted(want)
    # The database sends the changed URLs and those it cannot decode, never the unchanged ones.
    undecoded = {_PCT, _PCT25, _PAREN, _UNICODE, _QUERY, _FRAGMENT, _TRAILING, _PLAIN, _LOWER_HEX}
    assert sent.rows <= len(want) + len(undecoded & set(old)) + 2
    # `_changed` forgets each wanted URL no version has (here every one), as before.
    assert set(old_read(conn, NEW_STATE.adapter)) == set(old) - set(want)


def test_the_mixed_case_finds_the_files_that_changed(conn: Any) -> None:
    _seed(conn, NEW_STATE.adapter, REMEMBERED)
    want = old_want(VS[:2], _files(LISTING), REMEMBERED)
    # Changed or not handled, whatever the spelling: '' and a size of 99 or 1.
    assert sorted(want) == sorted(
        [_BLANK, _PCT, _PCT25, _UNICODE, _QUERY, _FRAGMENT, _TRAILING, _PLAIN, _PORT]
    )


@pytest.mark.parametrize("analyzed", [True, False], ids=["statistics", "no statistics"])
def test_changed_urls_at_hawaii_size_are_compared_in_one_join(
    conn: Any, admin: Any, analyzed: bool
) -> None:
    """40,000 remembered URLs against 40,000 listed files, five changed."""
    n = 40_000
    folder = "sessions/session2026/bills"
    cur = admin.cursor()
    cur.execute("alter table ingest.bulk_text_files set (autovacuum_enabled = false)")
    files = {
        key(f"{HOST}/{folder}/HB{i}_.HTM"): _listed(f"/{folder}/HB{i}_.HTM", 100 + i)
        for i in range(n)
    }
    urls = [f"{HOST}/{folder}/HB{i}_.HTM" for i in range(n)]
    marks = [marker(files[key(u)]) for u in urls]
    changed = {urls[i] for i in (0, 7, 19_999, 20_000, n - 1)}
    stored = ["old" if u in changed else m for u, m in zip(urls, marks, strict=True)]
    cur.execute(
        "insert into ingest.bulk_text_files (source, path, marker)"
        " select %s, p, m from unnest(%s::text[], %s::text[]) x(p, m)",
        (
            NEW_STATE.adapter,
            urls,
            stored,
        ),
    )
    if analyzed:
        cur.execute("analyze ingest.bulk_text_files")
    conn.cursor().execute("set statement_timeout = '20s'")
    started = time.monotonic()
    got = listings._remembered_changed(conn, NEW_STATE, files)
    took = time.monotonic() - started
    assert {u for u, _ in got} == changed
    assert took < 5, f"{took:.1f} s"
    c = conn.cursor()
    c.execute("set local enable_nestloop = off")
    keys = sorted(files)
    c.execute(
        "explain " + listings._CHANGED,
        (NEW_STATE.adapter, keys, [marker(files[k]) for k in keys]),
    )
    plan = "\n".join(r[0] for r in c.fetchall())
    assert "Hash Cond" in plan or "Merge Cond" in plan, plan
    assert "Nested Loop" not in plan and "SubPlan" not in plan, plan


def test_a_url_spelled_two_ways_keeps_one_folder_per_lower_case(conn: Any) -> None:
    a = f"{HOST}/Biennium/2025-26/Pdf/Bills/House Bills/1.pdf"
    b = f"{HOST}/biennium/2025-26/Pdf/Bills/House%20Bills/2.pdf"
    _seed(conn, NEW_STATE.adapter, {a: "", b: ""})
    folders = listings.remembered_folders(conn, NEW_STATE)
    new = {f.lower(): f for f in folders}
    old = old_folders(old_read(conn, NEW_STATE.adapter), [])
    # The old read had no order, so either spelling stood for the folder; IIS ignores case.
    assert new.keys() == old.keys()
    assert set(new.values()) <= {folder_of(a), folder_of(b)}


@pytest.mark.parametrize("remembered", [REMEMBERED, {}], ids=["mixed", "none"])
@pytest.mark.parametrize("listing", [LISTING, []], ids=["listing", "empty"])
def test_remember_writes_what_the_old_code_wrote(
    conn: Any, remembered: dict[str, str], listing: list[Listed]
) -> None:
    files = _files(listing)
    vs = [*VS, _version(8, _SAME)]  # two versions at one URL
    jobs = {"v5": "running"}  # another worker holds _UPPER
    left = listings._Fetched(_listed("x"), _PCT, [VS[6]], False)  # its fetch failed
    for state in (OLD_STATE, NEW_STATE):
        _seed(conn, state.adapter, remembered)
    old_remember(conn, OLD_STATE, vs, files, jobs, [left], set(), old_read(conn, OLD_STATE.adapter))
    listings._remember(conn, NEW_STATE, vs, files, jobs, [left], set())
    assert _table(conn, NEW_STATE.adapter) == _table(conn, OLD_STATE.adapter)
    written = {p for p, (_, w) in _table(conn, NEW_STATE.adapter).items() if w}
    assert written  # something changed, so the comparison checks a write
    same = files.get(key(_SAME))
    if same is not None and remembered.get(_SAME) == marker(same):
        assert _SAME not in written  # remembered with the same marker: left as it is


# --- 2. stored content hashes -----------------------------------------------------------------

SOURCE = "k1050-test"
SESSION = "2025-26"


def h(s: str) -> bytes:
    return hashlib.sha256(s.encode()).digest()


STORED: dict[tuple[str, str], bytes | None] = {
    (SOURCE, f"{SESSION}/HB 1"): h("one"),  # same in hand
    (SOURCE, f"{SESSION}/HB 2"): h("two"),  # changed in hand
    (SOURCE, f"{SESSION}/HB 3"): None,  # stored with no hash
    (SOURCE, f"{SESSION}/HB 4"): h("four"),  # not parsed in hand (None)
    (SOURCE, f"{SESSION}/HB 5"): h("five"),  # not in hand
    (SOURCE, "2023-24/HB 1"): h("one"),  # another session
    ("another-source", f"{SESSION}/HB 2"): h("two-new"),
}
IN_HAND: list[tuple[str, bytes | None]] = [
    (f"{SESSION}/HB 1", h("one")),
    (f"{SESSION}/HB 2", h("two-new")),
    (f"{SESSION}/HB 3", h("three")),
    (f"{SESSION}/HB 4", None),
    (f"{SESSION}/HB 6", h("six")),  # not stored
    (f"{SESSION}/HB 7", None),  # not stored, not parsed
    ("2023-24/HB 1", h("one")),  # outside the session's keys
]


def _seed_hashes(admin: Any) -> None:
    cur = admin.cursor()
    cur.execute("set session_replication_role = replica")  # no bills: skip the foreign key
    for (source, k), v in STORED.items():
        cur.execute(
            "insert into core.bill_source_ids (source, source_key, bill_id, content_hash)"
            " values (%s, %s, gen_random_uuid(), %s)",
            (source, k, v),
        )
    cur.execute("set session_replication_role = origin")


def old_stored_hashes(conn: Any, like: str) -> dict[str, bytes]:
    """The old read (Kansas and South Dakota; Maine had no `like`), verbatim."""
    cur = conn.cursor()
    cur.execute(
        "select source_key, content_hash from core.bill_source_ids"
        " where source = %s and source_key like %s and content_hash is not null",
        (SOURCE, like),
    )
    hashes = {str(k): bytes(h) for k, h in cur.fetchall()}
    conn.commit()
    return hashes


def _unchanged(stored: dict[str, bytes], local: bytes | None, k: str) -> bool:
    """The old decision: stored, parsed, and the same hash."""
    s = stored.get(k)
    return s is not None and local is not None and local == s


@pytest.mark.parametrize("like", [f"{SESSION}/%", "%"], ids=["session", "any"])
def test_stored_hashes_give_the_old_decisions(conn: Any, admin: Any, like: str) -> None:
    _seed_hashes(admin)
    old = old_stored_hashes(conn, like)
    hashes: dict[str, bytes] = {}
    asked: set[str] = set()
    sent = Counting(conn)
    read_stored(sent, SOURCE, like, IN_HAND, hashes, asked)
    for k, local in IN_HAND:
        if local is not None:
            assert hashes.get(k) == old.get(k), k
        assert _unchanged(hashes, local, k) == _unchanged(old, local, k), k
    # A key with no hash in hand (HB 4, HB 7) is never skipped, so it is not asked about.
    assert asked == {k for k, local in IN_HAND if local is not None}
    # Only the keys whose stored hash differs come back: HB 2, HB 3 and HB 6, never HB 1 (the
    # same), HB 4 or HB 7 (nothing in hand), or HB 5 (not in hand).
    # 2023-24/HB 1 comes back too when the session's `like` leaves it out (none stored).
    assert sent.rows == (3 if like == "%" else 4)
    assert [k for k, local in IN_HAND if _unchanged(hashes, local, k)] == [f"{SESSION}/HB 1"] + (
        ["2023-24/HB 1"] if like == "%" else []
    )


def test_a_key_is_read_once_a_run_and_a_popped_key_stays_unknown(conn: Any, admin: Any) -> None:
    _seed_hashes(admin)
    like = f"{SESSION}/%"
    old = old_stored_hashes(conn, like)
    hashes: dict[str, bytes] = {}
    asked: set[str] = set()
    read_stored(conn, SOURCE, like, IN_HAND[:2], hashes, asked)
    # The run commits HB 2: the old snapshot kept its stored hash; so does the cache.
    cur = conn.cursor()
    cur.execute(
        "update core.bill_source_ids set content_hash = %s where source = %s and source_key = %s",
        (h("two-new"), SOURCE, f"{SESSION}/HB 2"),
    )
    conn.commit()
    sent = Counting(conn)
    read_stored(sent, SOURCE, like, IN_HAND, hashes, asked)
    # HB 3, HB 6 and 2023-24/HB 1 differ; HB 1 and HB 2 are not asked again, HB 4 never
    assert sent.rows == 3
    held = [k for k, local in IN_HAND if local is not None]
    assert {k: hashes.get(k) for k in held} == {k: old.get(k) for k in held}
    # South Dakota forgets a committed bill's hash: neither read finds it again this run.
    hashes.pop(f"{SESSION}/HB 2")
    old.pop(f"{SESSION}/HB 2")
    read_stored(conn, SOURCE, like, IN_HAND, hashes, asked)
    assert hashes.get(f"{SESSION}/HB 2") is None is old.get(f"{SESSION}/HB 2")


def test_a_key_twice_in_hand_and_nothing_in_hand(conn: Any, admin: Any) -> None:
    _seed_hashes(admin)
    like = "%"
    old = old_stored_hashes(conn, like)
    hashes: dict[str, bytes] = {}
    asked: set[str] = set()
    k = f"{SESSION}/HB 1"
    read_stored(conn, SOURCE, like, [(k, h("one")), (k, h("other"))], hashes, asked)
    assert hashes == {k: old[k]}
    sent = Counting(conn)
    read_stored(sent, SOURCE, like, [], hashes, asked)
    assert sent.rows == 0 and hashes == {k: old[k]}
