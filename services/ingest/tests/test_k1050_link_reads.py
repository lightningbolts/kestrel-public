"""Statute links read only the bill versions that changed (K-1050, decision 0917).

The database tests run as kestrel_normalizer inside one transaction that is rolled back. A run that
commits in batches gets a connection whose commit is a savepoint, so a test can stop it part way and
roll back only the unfinished batch. Each scenario compares the links an incremental pass leaves
with the links a full rebuild from nothing writes.
"""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_state, ensure_us
from kestrel_ingest.pipeline.commit import set_versions_sections
from kestrel_ingest.statutes import finders, store, us_links
from kestrel_ingest.statutes.states import registry
from kestrel_ingest.text.sections import Section

US = store.US
SESSION = "K1050-test-119"

# --- the finder versions ------------------------------------------------------------------------

# Each code's cite finder version and the fingerprint of its source (finders.fingerprint). When a
# finder changes, bump its number in kestrel_ingest/statutes/finders.py and set both here: the next
# links pass then reads every version of that code once.
FINDERS: dict[str, tuple[int, str]] = {
    "us": (1, "b319cf153d5735ee119b7ef35f403273be047420c4e2756868e716eab2d1166a"),
    "ak": (1, "fc718cdf5dd2013435793a2c256e48712a8bfbd94d7890571b14fed6ba43e86c"),
    "al": (1, "774c5538b1bcb9dc2f5383fa561b52f5cc5e81fbaef60d7c087798ab257b5edf"),
    "az": (1, "6d7c1c787e1b5b13e86edf7612a348d0f574460651b79083de1b0a7ddeb95106"),
    "ca": (1, "4a05cfdb7ed7314484522374ac70404544dd4f87fc7ff1113e765bd5f9e878cf"),
    "co": (1, "8588b1df47a6894ee43429e7f179ea1815c3a995d0bd2cb22bf840da726ac44c"),
    "ct": (2, "93d8cb469072d0b6f297cfc17ee430f1a4f73b2eedcbbed3752576f10ab9b95e"),
    "dc": (2, "e8b8e4c9f3d3f2f25fad10d1f9d3e835c263f15c532d9fc4328bac11dc6b8890"),
    "de": (1, "48b7e5feaa3e887d502fde2ed88fab52c2aa366484873a2a995c4e274504fd85"),
    "fl": (1, "fc7da7e795911504e8f8af1347cd5a88591aa63d55a2da3341b57f2051173c52"),
    "hi": (1, "2e19e1ab645487084d0de1f504ed0a7f1e8c1096de612ef536a9cbcc82919e8e"),
    "ia": (1, "280eb53ccea2264e3314915ca9b45b4d21330e63205ab37431a76786f1cb3956"),
    "id": (1, "f003f4776f00b82d60ce8f2727364bd89d95f050911c10fe0342f4c6c662d506"),
    "il": (1, "900e6f00e64b4ccfaf60103c76fd29a629bb189392c44367b154fe639f06c8b3"),
    "in": (1, "f532a11332bd8a90ff2cee251485a58aafd7178eed468afc8e8b61804a3309ae"),
    "ks": (1, "ac42599488a37b175ccc25407b6a6415a098c3651ffecff23382eac197226414"),
    "ky": (1, "03388f7fb72400a317014a0380d2a28c3ec65875c6384b742e8691e3ae2a94aa"),
    "la": (1, "b2288b3c5635f6e5fd3c4effb00faed33c63f3d424291317c44c7bc81a3c352d"),
    "ma": (1, "2a0bef8ff3a8df117bfb603f4413acc2ca9d1263e91af3f9bb351d967c51f6dc"),
    "md": (1, "ca2385540576067ad4767cd6048b62c4210f39c45245456207ee63ea8aef6edb"),
    "me": (1, "a2456aef50061b7efb9fe73455da483628489bf2541cf57deeead9e277abd6fa"),
    "mi": (1, "fcf19c4d2c03fac83b9fdbda992168a7af427e130624bc1f23de28329f7f37f2"),
    "mn": (1, "5f8cb79c0330e76e985bc0c3a321de011f1e6e47fbee502d37d52b199cbf4019"),
    "mo": (1, "1b8b65485e644b5c4e3557d49c7a73d758bad0c58ea6673d43bc35738f449d46"),
    "mt": (1, "539e7f7d06b3e245526278fa7d369b0fdb31f692233a6c5a48ffc6f7cac3f245"),
    "nc": (1, "c2e7731051104d4221f003478874dccbf0e06bd2b8535b00f23265addd8eae0b"),
    "nd": (1, "8410008a97bce724824487111b50253616a538c55ea211425e7d3b5404a2f104"),
    "ne": (1, "fcedee07ba016c27259816d09d9a5b31c8d3bae9b26b228631da481d4f6aac2e"),
    "nh": (1, "eaa3d7842129a5109767a76406fc94500cfeba686fe261a476a8e23bb1716ac4"),
    "nj": (1, "b7f5d2021c9727c39a76052d074d440cf2315e2efa16c4d55a77e1508884f64e"),
    "nm": (1, "35c7c07cd03214e5a43e869ef8a4ca99bc7886dc018548711679b69a73800ea4"),
    "nv": (1, "397e6e884c0d3339c8c502fda03dc4078d4c2e822831b6c593c6951f214e4e25"),
    "ny": (1, "082bfdf4f473c6573c0a55caecd247d161660645a7f97dbdc31a8ba4c91ae2e2"),
    "or": (1, "5d04ce2033624f422c678df669e1f5e682a82038e69ebabcfa54612bc72208c2"),
    "pa": (1, "95629a924cb649c0fe56114bd7c776381be0ded6cd0c39617f7467ba69429c9e"),
    "ri": (1, "7ecdfc5d48baa853dca7ff41b48035605ef823e219e46515e98385b7a79068b6"),
    "sc": (1, "723bc1b22451be1bbeadf437646a128efceed97e62baf21f4d7898bd134dd206"),
    "sd": (1, "9a7c2b47f83fe2db16d6b10c6dc82102acd8f587657cd50b1d5004297c0d52f6"),
    "tx": (1, "9cba7d71a667419525358bb6bb29b842642875ce99576bf5c055477ed7018093"),
    "ut": (1, "eb395d96db9582afe1dfc90fafefa8da597dce44a8ec38462e486ab9225ca16f"),
    "va": (1, "5241644738c33ea5e85f2be193504816cc7f83ff441b562406fff9b3f17ad37f"),
    "vt": (1, "ad534a2ef9d3a2197e74104c5a0eeb850be90a699f801b144a1afd26aaac0a46"),
    "wi": (1, "c7f2cec12246a431135c8a15754ccdb6a706bed490396e8e77d7481144e82aca"),
    "wv": (1, "655b09ad681a4c3848ede1fa9d2a123b582eb541c38823e8ee2813b51cd2ac53"),
    "wy": (1, "3666f122af689091eded09652b8b2d73d6ff77a610701100cf2e33e42479b06b"),
}


def _current() -> dict[str, tuple[int, str]]:
    out = {
        "us": (finders.US_FINDER_VERSION, finders.fingerprint(us_links.links_in, store._us_wanted))
    }
    for abbr, code in registry().items():
        version = int(finders.finder_tag(abbr).split(":")[1])
        out[abbr] = (
            version,
            finders.fingerprint(type(code).cites_in_text, store._state_wanted, owner=code),
        )
    return out


def test_every_finder_version_matches_its_source() -> None:
    current = _current()
    assert set(current) == set(FINDERS), "a code was added or removed: list it in FINDERS"
    for abbr, (version, digest) in sorted(current.items()):
        pinned_version, pinned_digest = FINDERS[abbr]
        if digest != pinned_digest:
            assert version > pinned_version, (
                f"the {abbr} cite finder changed: bump its version in statutes/finders.py and set "
                f"FINDERS[{abbr!r}] = ({pinned_version + 1}, {digest!r})"
            )
            pytest.fail(f"set FINDERS[{abbr!r}] = ({version}, {digest!r})")
        assert version == pinned_version, f"FINDERS[{abbr!r}] still has version {pinned_version}"


def test_a_changed_pattern_changes_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    before = finders.fingerprint(us_links.links_in, store._us_wanted)
    finders._module_tree.cache_clear()
    source, tree = finders._module_tree(us_links.__name__)
    changed = source.replace("re.compile(", "re.compile( ")
    assert changed != source
    monkeypatch.setattr(finders, "_module_tree", lambda name: (changed, tree))
    assert finders.fingerprint(us_links.links_in, store._us_wanted) != before


# --- the database -------------------------------------------------------------------------------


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


class Batches:
    """A connection whose commit is a savepoint; `crash` drops the work since the last one."""

    def __init__(self, conn: Any, after_list: Callable[[], None] | None = None) -> None:
        self.conn = conn
        self.after_list = after_list
        self.commits = 0
        conn.cursor().execute("savepoint batch")

    def cursor(self) -> Any:
        return _Cursor(self.conn.cursor(), self)

    def commit(self) -> None:
        self.commits += 1
        cur = self.conn.cursor()
        cur.execute("release savepoint batch")
        cur.execute("savepoint batch")

    def crash(self) -> None:
        self.conn.cursor().execute("rollback to savepoint batch")


class _Cursor:
    def __init__(self, cur: Any, owner: Batches) -> None:
        self._cur = cur
        self._owner = owner

    def execute(self, sql: str, args: Any = None) -> None:
        self._cur.execute(sql, args or ())
        if sql.startswith("select v.id, v.bill_id") and self._owner.after_list:
            hook, self._owner.after_list = self._owner.after_list, None
            hook()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cur, name)


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    return [tuple(r) for r in cur.fetchall()]


def _session(conn: Any, jurisdiction: str, identifier: str) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, 'Test session', 'regular', true, '2025-01-03')"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (jurisdiction, identifier),
    )
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (jurisdiction, identifier),
    )
    return str(cur.fetchone()[0])


def _bill(conn: Any, jurisdiction: str, number: int) -> str:
    session = _session(conn, jurisdiction, SESSION)
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values (%s, %s, 'HB', %s, %s, 'A test bill',"
        " 'introduced', '\\x00', now()) returning id::text",
        (jurisdiction, session, number, f"HB {number}"),
    )
    return str(cur.fetchone()[0])


def _version(
    conn: Any, bill: str, key: str, bodies: list[str], ids: list[str] | None = None
) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, %s, 'Introduced', 1, %s) returning id::text",
        (bill, key, f"https://example.test/{bill}/{key}.pdf"),
    )
    version = str(cur.fetchone()[0])
    for ordinal, body in enumerate(bodies, start=1):
        if ids:
            cur.execute(
                "insert into core.bill_version_sections (id, version_id, ordinal, heading,"
                " change_kind, body, char_start, char_end)"
                " values (%s, %s, %s, 'Sec.', 'amend', %s, 0, %s)",
                (ids[ordinal - 1], version, ordinal, body, len(body)),
            )
        else:
            cur.execute(
                "insert into core.bill_version_sections (version_id, ordinal, heading,"
                " change_kind, body, char_start, char_end)"
                " values (%s, %s, 'Sec.', 'amend', %s, 0, %s)",
                (version, ordinal, body, len(body)),
            )
    return version


def _rewrite(conn: Any, version: str, bodies: list[str]) -> None:
    """Replace a version's split the way the text job does (one delete, one insert)."""
    sections = [
        Section(i, "Sec.", None, "amend", body, 0, len(body)) for i, body in enumerate(bodies, 1)
    ]
    set_versions_sections(conn.cursor(), [(version, sections, False)])


def _cite(n: int) -> str:
    return f"Section {n} of title 5, United States Code, is amended."


def links(conn: Any, jurisdiction: str) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select cite, kind, bill_id::text, version_id::text, section_id::text, ancestors"
        "  from core.statute_bill_links where jurisdiction_id = %s"
        " order by section_id, cite, kind",
        jurisdiction,
    )


def rebuilt(conn: Any, jurisdiction: str) -> list[tuple[Any, ...]]:
    """The links a full pass writes from nothing, then the incremental state put back."""
    cur = conn.cursor()
    cur.execute("savepoint rebuilt")
    cur.execute("delete from core.statute_bill_links where jurisdiction_id = %s", (jurisdiction,))
    cur.execute(
        "delete from ingest.statute_link_versions where jurisdiction_id = %s", (jurisdiction,)
    )
    store.refresh_links(conn, jurisdiction, full=True)
    got = links(conn, jurisdiction)
    cur.execute("rollback to savepoint rebuilt")
    return got


def read(conn: Any, jurisdiction: str, **kwargs: Any) -> dict[str, int]:
    stats: dict[str, int] = {}
    counts = store.refresh_links(conn, jurisdiction, stats=stats, **kwargs)
    return {**counts, **stats}


def _nodes(conn: Any) -> None:
    for cite, level, parent in (
        ("5 U.S.C.", "title", None),
        ("5 U.S.C. ch. 5", "chapter", "5 U.S.C."),
        ("5 U.S.C. 551", "section", "5 U.S.C. ch. 5"),
        ("5 U.S.C. 553", "section", "5 U.S.C. ch. 5"),
    ):
        conn.cursor().execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite,"
            " sort_key, source_url, official_url) values (%s, %s, %s, %s, %s,"
            " 'https://uscode.house.gov/', 'https://uscode.house.gov/')"
            " on conflict do nothing",
            (US, cite, level, parent, cite),
        )


def test_writing_sections_moves_the_version_revision(conn: Any) -> None:
    ensure_us(conn)
    bill = _bill(conn, US, 105001)
    version = _version(conn, bill, "v1", [_cite(1), _cite(2)])

    def rev() -> int:
        sql = "select sections_rev from core.bill_versions where id = %s"
        return int(rows(conn, sql, version)[0][0])

    assert rev() == 2  # two inserts
    conn.cursor().execute(
        "update core.bill_version_sections set body = 'x' where version_id = %s", (version,)
    )
    assert rev() == 3  # one statement, one move
    _rewrite(conn, version, [_cite(3)])
    assert rev() == 5  # a rewrite is a delete and an insert
    # Deleting the version deletes its sections through the foreign key without an error.
    conn.cursor().execute("delete from core.bill_versions where id = %s", (version,))
    assert rows(
        conn, "select count(*) from core.bill_version_sections where version_id = %s", version
    ) == [(0,)]


def test_an_incremental_pass_reads_only_changed_versions_and_matches_a_full_pass(
    conn: Any,
) -> None:
    ensure_us(conn)
    _nodes(conn)
    a, b, c, d, e = (_bill(conn, US, 105100 + i) for i in range(5))
    a1 = _version(conn, a, "v1", [_cite(551), "No cite here."])
    a2 = _version(conn, a, "v2", [_cite(552)])
    b1 = _version(conn, b, "v1", [_cite(601)])
    c1 = _version(conn, c, "v1", ["SEC. 1. Short title."])
    d1 = _version(conn, d, "d1", [_cite(701)])
    _version(conn, e, "v1", ["SEC. 1. Short title."])
    first = read(conn, US)
    assert first["versions_read"] == 6 and first["links_added"] == 4
    assert read(conn, US) == {
        "links_added": 0,
        "links_deleted": 0,
        "versions_filled": 0,
        "versions_read": 0,
        "versions_left": 0,
        "body_bytes": 0,
    }

    _rewrite(conn, a2, [_cite(553)])  # sections changed
    a3 = _version(conn, a, "v3", [_cite(554)])  # a new version
    cur = conn.cursor()
    cur.execute("update core.bill_versions set removed_at = now() where id = %s", (b1,))
    cur.execute("update core.bill_versions set text_sha256 = '\\x01' where id = %s", (c1,))
    # A carried-over bill is merged: its version moves and the copy is deleted (K-999's merge).
    cur.execute("update core.bill_versions set bill_id = %s where id = %s", (e, d1))
    cur.execute("delete from core.bills where id = %s", (d,))
    second = read(conn, US)
    assert second["versions_read"] == 4  # a2, a3, c1 and the moved d1; not a1, nor e's own
    assert second["links_deleted"] == 1  # b1's link (a2's old one went with its section)
    got = links(conn, US)
    assert got == rebuilt(conn, US)
    assert {(r[0], r[2]) for r in got} == {
        ("5 U.S.C. 551", a),
        ("5 U.S.C. 553", a),
        ("5 U.S.C. 554", a),
        ("5 U.S.C. 701", e),
    }
    assert [r[5] for r in got if r[0] == "5 U.S.C. 553"] == [["5 U.S.C. ch. 5", "5 U.S.C."]]
    assert read(conn, US, full=True)["links_added"] == 0
    assert links(conn, US) == got
    assert a1 and a3

    # A removed version that comes back is read again: its row went with its links.
    cur.execute("update core.bill_versions set removed_at = null where id = %s", (b1,))
    third = read(conn, US)
    assert third["versions_read"] == 1 and third["links_added"] == 1
    assert links(conn, US) == rebuilt(conn, US)


def test_a_new_finder_version_reads_every_version_once(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ensure_us(conn)
    bill = _bill(conn, US, 105200)
    _version(conn, bill, "v1", [_cite(551)])
    _version(conn, bill, "v2", [_cite(552)])
    read(conn, US)
    assert read(conn, US)["versions_read"] == 0
    monkeypatch.setattr(finders, "US_FINDER_VERSION", finders.US_FINDER_VERSION + 1)
    assert read(conn, US)["versions_read"] == 2
    assert read(conn, US)["versions_read"] == 0


def test_a_state_code_reads_only_changed_versions(conn: Any) -> None:
    wv = registry()["wv"]
    ensure_state(conn, "wv")
    j = wv.jurisdiction_id
    bill = _bill(conn, j, 105300)
    v1 = _version(conn, bill, "v1", ["W. Va. Code § 1-1-1 is amended to read as follows:"])
    _version(conn, bill, "v2", ["W. Va. Code § 1-1-2 is amended to read as follows:"])
    assert read(conn, j)["versions_read"] == 2
    _rewrite(conn, v1, ["W. Va. Code § 1-1-3 is amended to read as follows:"])
    again = read(conn, j)
    assert again["versions_read"] == 1
    assert again["links_added"] == 1
    got = links(conn, j)
    assert sorted(r[0] for r in got) == ["W. Va. Code § 1-1-2", "W. Va. Code § 1-1-3"]
    assert got == rebuilt(conn, j)


def test_a_run_stopped_part_way_continues_where_it_was(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ensure_us(conn)
    bill = _bill(conn, US, 105400)
    v1 = _version(conn, bill, "v1", [_cite(551), _cite(552)])
    v2 = _version(conn, bill, "v2", [_cite(553), _cite(554)])
    monkeypatch.setattr(store, "_US_BATCH", 1)
    real = store._apply_batch
    calls = {"n": 0}

    def stops_on_the_fourth(*args: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 4:
            raise RuntimeError("worker stopped")
        return real(*args)

    monkeypatch.setattr(store, "_apply_batch", stops_on_the_fourth)
    batches = Batches(conn)
    with pytest.raises(RuntimeError):
        store.refresh_links(batches, US, commit_batches=True)
    batches.crash()
    recorded = rows(
        conn,
        "select version_id::text from ingest.statute_link_versions where jurisdiction_id = %s"
        "   and version_id in (%s, %s) and finder = 'us:1'",
        US,
        v1,
        v2,
    )
    # v1 was recorded with the batch that showed it finished; v2's second section never committed,
    # so v2 is not recorded although its first section's link is.
    assert recorded == [(v1,)]
    monkeypatch.setattr(store, "_apply_batch", real)
    after = read(conn, US)
    assert after["versions_read"] == 1
    assert links(conn, US) == rebuilt(conn, US)


def test_a_version_rewritten_during_a_run_is_read_again(conn: Any) -> None:
    ensure_us(conn)
    bill = _bill(conn, US, 105500)
    version = _version(conn, bill, "v1", [_cite(551)])
    batches = Batches(conn, after_list=lambda: _rewrite(conn, version, [_cite(552)]))
    store.refresh_links(batches, US, commit_batches=True)
    # The pass read the new text but recorded the revision it listed: the next one reads it again.
    assert read(conn, US)["versions_read"] == 1
    assert read(conn, US)["versions_read"] == 0
    assert links(conn, US) == rebuilt(conn, US)


def _v7(seconds_ago: float) -> str:
    ms = int((time.time() - seconds_ago) * 1000)
    rand = secrets.token_hex(10)
    h = f"{ms:012x}7{rand[:3]}{8 + int(rand[3], 16) % 4:x}{rand[4:7]}{rand[7:19]}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


@contextmanager
def later(conn: Any) -> Iterator[None]:
    """Write in a subtransaction: its rows have a newer transaction id than rows written outside
    one, and than those of every earlier one."""
    cur = conn.cursor()
    cur.execute("savepoint later")
    yield
    cur.execute("release savepoint later")


def _activity(conn: Any, jurisdiction: str, cite: str, ago: str) -> None:
    conn.cursor().execute(
        "insert into core.statute_activity (jurisdiction_id, cite, session_id, bills, sections,"
        " computed_at) values (%s, %s, %s, 1, 1, now() - %s::interval)",
        (jurisdiction, cite, _session(conn, jurisdiction, SESSION), ago),
    )


def _old_link(conn: Any, version: str, cite: str, days_ago: float = 3) -> None:
    """The link an old pass stored for the version's first section, `days_ago`."""
    conn.cursor().execute(
        "insert into core.statute_bill_links (id, jurisdiction_id, cite, kind, bill_id,"
        " version_id, section_id) select %s, %s, %s, 'amends', v.bill_id, v.id, s.id"
        " from core.bill_versions v join core.bill_version_sections s on s.version_id = v.id"
        " where v.id = %s and s.ordinal = 1",
        (_v7(days_ago * 86400), US, cite, version),
    )


def _forget(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("delete from ingest.statute_link_versions where jurisdiction_id = %s", (US,))
    cur.execute("delete from core.statute_activity")


def _old_pass_ended(conn: Any) -> None:
    """A row of a pass three days ago, and the last complete pass, an hour ago."""
    with later(conn):
        _activity(conn, US, "5 U.S.C. 1", "3 days")
    with later(conn):
        _activity(conn, US, "5 U.S.C. 2", "1 hour")


def test_the_first_pass_reads_only_what_the_database_cannot_vouch_for(conn: Any) -> None:
    ensure_us(conn)
    _forget(conn)
    bill, other = _bill(conn, US, 105600), _bill(conn, US, 105601)
    cur = conn.cursor()
    # As the last complete pass left them: three with a link, the rest with none stored.
    linked = _version(conn, bill, "linked", [_cite(551), "No cite."])
    polled = _version(conn, bill, "polled", [_cite(552)])
    for version, cite in ((linked, "5 U.S.C. 551"), (polled, "5 U.S.C. 552")):
        _old_link(conn, version, cite)
    no_cite = _version(conn, bill, "no-cite", ["Short title."])
    empty = _version(conn, bill, "empty", [])
    # Its links went while it was removed or on the copy the merge deleted.
    restored = _version(conn, bill, "restored", [_cite(553)])
    moved = _version(conn, bill, "moved", [_cite(554)])
    merged = _version(conn, bill, "merged", [_cite(555)])
    half_read = _version(conn, bill, "half", [_cite(556), _cite(557)])
    edited = _version(conn, bill, "edited", [_cite(558)])
    _old_link(conn, edited, "5 U.S.C. 558")
    _old_pass_ended(conn)
    with later(conn):  # since then
        new = _version(conn, bill, "new", [_cite(559)])
        for version in (polled, empty, restored, half_read):  # what a commit of the bill writes
            cur.execute("update core.bill_versions set removed_at = null where id = %s", (version,))
        for version in (moved, merged):
            cur.execute(
                "update core.bill_versions set bill_id = %s where id = %s", (other, version)
            )
        # A later pass stopped after the restored version's first section.
        _old_link(conn, half_read, "5 U.S.C. 556", days_ago=0)
        cur.execute(
            "update core.bill_version_sections set body = %s where version_id = %s",
            (_cite(560), edited),
        )
    first = read(conn, US)
    covered = {linked, polled, no_cite, empty}
    assert first["versions_filled"] == len(covered)
    assert first["versions_read"] == len({restored, moved, merged, half_read, edited, new})
    assert links(conn, US) == rebuilt(conn, US)
    again = read(conn, US)
    assert again["versions_filled"] == 0 and again["versions_read"] == 0


def test_a_stopped_first_fill_goes_on_where_it_was(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ensure_us(conn)
    _forget(conn)
    bill = _bill(conn, US, 105610)
    for i in range(5):
        _version(conn, bill, f"v{i}", ["Short title."])
    _old_pass_ended(conn)
    monkeypatch.setattr(store, "_FILL_VERSIONS", 2)
    batches = Batches(conn)
    real, calls = _Cursor.execute, {"n": 0}

    def stops_on_the_second(self: Any, sql: str, args: Any = None) -> None:
        if sql == store._FILL_CHUNK:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("worker stopped")
        real(self, sql, args)

    monkeypatch.setattr(_Cursor, "execute", stops_on_the_second)
    with pytest.raises(RuntimeError):
        store.refresh_links(batches, US, commit_batches=True)
    batches.crash()
    assert rows(
        conn,
        "select count(*) from ingest.statute_link_versions where jurisdiction_id = %s"
        " and finder = 'us:1'",
        US,
    ) == [(2,)]
    rest = read(conn, US)
    assert rest["versions_filled"] == 3 and rest["versions_read"] == 0


def test_a_fill_chunk_that_times_out_is_read_instead(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ensure_us(conn)
    _forget(conn)
    bill = _bill(conn, US, 105620)
    for i in range(3):
        _version(conn, bill, f"v{i}", [_cite(600 + i)])
    _old_pass_ended(conn)
    monkeypatch.setattr(store, "_FILL_VERSIONS", 2)
    monkeypatch.setattr(store, "FILL_TIMEOUT", "300ms")
    slow = store._FILL_CHUNK.replace(
        "from old, chunk c", "from (select pg_sleep(2)) z, old, chunk c"
    )
    assert slow != store._FILL_CHUNK
    monkeypatch.setattr(store, "_FILL_CHUNK", slow)
    before = rows(conn, "show statement_timeout")
    first = read(conn, US)
    assert first["versions_filled"] == 0 and first["versions_read"] == 3
    assert rows(conn, "show statement_timeout") == before
    assert links(conn, US) == rebuilt(conn, US)


def test_no_anchor_means_no_fill(conn: Any) -> None:
    ensure_us(conn)
    conn.cursor().execute("delete from core.statute_activity where jurisdiction_id = %s", (US,))
    conn.cursor().execute(
        "delete from ingest.statute_link_versions where jurisdiction_id = %s", (US,)
    )
    bill = _bill(conn, US, 105700)
    _version(conn, bill, "v1", [_cite(551)], ids=[_v7(10 * 86400)])
    first = read(conn, US)
    assert first["versions_filled"] == 0 and first["versions_read"] >= 1


def test_a_daily_limit_spreads_the_reading_over_runs(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ensure_us(conn)
    conn.cursor().execute(
        "delete from ingest.statute_link_versions where jurisdiction_id = %s", (US,)
    )
    conn.cursor().execute("delete from core.statute_activity where jurisdiction_id = %s", (US,))
    monkeypatch.setattr(store, "_US_VERSIONS", 1)
    bill = _bill(conn, US, 105800)
    _version(conn, bill, "v1", [_cite(551)])
    _version(conn, bill, "v2", [_cite(552)])
    total = rows(
        conn,
        "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s and v.removed_at is null",
        US,
    )[0][0]
    first = read(conn, US, max_bytes=1)
    assert first["versions_read"] == 1 and first["versions_left"] == total - 1
    rest = read(conn, US)
    assert rest["versions_read"] == total - 1 and rest["versions_left"] == 0
    assert links(conn, US) == rebuilt(conn, US)


def _unread(conn: Any, *versions: str) -> int:
    """How many of these versions are not recorded as read."""
    return int(
        rows(
            conn,
            "select count(*) from unnest(%s::uuid[]) x(id) where not exists ("
            " select from ingest.statute_link_versions r where r.version_id = x.id"
            "   and r.finder like '%%:%%')",
            list(versions),
        )[0][0]
    )


def test_a_code_the_cap_left_unread_is_read_by_the_next_run(conn: Any) -> None:
    """The cap was used up by an earlier code: this one reads nothing, but the command still
    stamps its activity, which must not make its versions look covered."""
    ensure_us(conn)
    _forget(conn)
    bill = _bill(conn, US, 105810)
    versions = [  # written ten days ago
        _version(conn, bill, f"v{i}", [_cite(610 + i)], ids=[_v7(10 * 86400)]) for i in range(2)
    ]
    first = read(conn, US, max_bytes=0)
    assert first["versions_read"] == 0 and first["versions_filled"] == 0
    assert _unread(conn, *versions) == 2
    _old_pass_ended(conn)  # what a capped run's activity rows look like days later
    second = read(conn, US)
    assert second["versions_filled"] == 0 and second["versions_read"] == 2
    assert links(conn, US) == rebuilt(conn, US)


def test_a_capped_full_pass_goes_on_and_ends(conn: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_us(conn)
    _forget(conn)
    monkeypatch.setattr(store, "_US_VERSIONS", 1)
    bill = _bill(conn, US, 105820)
    versions = [_version(conn, bill, f"v{i}", [_cite(620 + i)]) for i in range(4)]
    read(conn, US)
    assert _unread(conn, *versions) == 0
    left = [read(conn, US, full=True, max_bytes=1)["versions_left"] for _ in range(2)]
    assert left == [3, 2]  # the second run went on, it did not start again
    assert _unread(conn, *versions) == 2
    assert read(conn, US, max_bytes=1)["versions_left"] == 1  # a plain run goes on too
    assert read(conn, US)["versions_left"] == 0
    assert _unread(conn, *versions) == 0
    assert read(conn, US, full=True)["versions_read"] == 4  # a finished pass can start again


def test_the_command_spreads_one_full_pass_over_every_code(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Capped `links --full` runs read each code once, then start again only when all are done."""
    from kestrel_ingest.backfill import db as backfill_db
    from kestrel_ingest.statutes.__main__ import main

    wv = registry()["wv"].jurisdiction_id
    ensure_us(conn)
    ensure_state(conn, "wv")
    _forget(conn)
    monkeypatch.setattr(store, "_US_VERSIONS", 1)
    monkeypatch.setattr(store, "statute_jurisdictions", lambda _: [US, wv])
    us_bill, wv_bill = _bill(conn, US, 105830), _bill(conn, wv, 105831)
    versions = [_version(conn, us_bill, f"v{i}", [_cite(630 + i)]) for i in range(2)]
    versions += [
        _version(conn, wv_bill, f"v{i}", [f"W. Va. Code § 1-1-{i} is amended to read:"])
        for i in range(1, 3)
    ]

    class Kept(Batches):
        def close(self) -> None:
            pass

    monkeypatch.setattr(backfill_db, "connect", lambda: Kept(conn))
    left = []
    for _ in range(4):
        assert main(["links", "--full", "--max-mb", "0.00001"]) == 0
        left.append(_unread(conn, *versions))
    assert left == [3, 2, 1, 0]
    assert links(conn, US) == rebuilt(conn, US) and links(conn, wv) == rebuilt(conn, wv)
    assert main(["links", "--full", "--max-mb", "0.00001"]) == 0
    assert _unread(conn, *versions) == 3  # all done, so this one began a new pass


def test_a_change_to_the_law_tree_needs_no_body_read(conn: Any) -> None:
    """Cites come from section text alone; the tree only feeds the ancestors and part bills,
    which every run rebuilds over the whole code. A node added, moved or removed is right after
    the next run without reading any section again."""
    ensure_us(conn)
    _nodes(conn)
    bill = _bill(conn, US, 105900)
    _version(conn, bill, "v1", [_cite(551), _cite(557)])
    read(conn, US)
    before = {r[0]: r[5] for r in links(conn, US) if r[2] == bill}
    assert before["5 U.S.C. 557"] == []  # no node yet
    cur = conn.cursor()
    cur.execute(
        "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
        " source_url, official_url) values (%s, '5 U.S.C. 557', 'section', '5 U.S.C. ch. 5',"
        " '5 U.S.C. 557', 'https://uscode.house.gov/', 'https://uscode.house.gov/')",
        (US,),
    )
    cur.execute(
        "update core.statute_nodes set removed_at = now()"
        " where jurisdiction_id = %s and cite = '5 U.S.C. ch. 5'",
        (US,),
    )
    after = read(conn, US)
    assert after["versions_read"] == 0 and after["body_bytes"] == 0
    got = {r[0]: r[5] for r in links(conn, US) if r[2] == bill}
    assert got["5 U.S.C. 557"] == [] and got["5 U.S.C. 551"] == []  # the chain stops at ch. 5
    cur.execute(
        "update core.statute_nodes set removed_at = null"
        " where jurisdiction_id = %s and cite = '5 U.S.C. ch. 5'",
        (US,),
    )
    assert read(conn, US)["versions_read"] == 0
    got = {r[0]: r[5] for r in links(conn, US) if r[2] == bill}
    assert got["5 U.S.C. 557"] == ["5 U.S.C. ch. 5", "5 U.S.C."]
    assert links(conn, US) == rebuilt(conn, US)
