"""Text already read from a version's URL, for another version of the same URL (K-289).

Open States and a fast adapter can list one printed file as two versions, and a source can list
one file under two labels. Each version's `fetch_text` job used to fetch and parse the file
again. Before fetching, the job worker (`fetch.fetch_text`) and the fleet's claimer
(`fleet.Fleet`) now look for another version with text whose file came from the same URL, and
publish that text, line map and payload for this version too (decision 0367).

A URL can serve a new file later (a "current version" link), so the earlier text is taken only
when its file was fetched from this URL no more than REUSE_WINDOW before this version appeared
(the time in its uuid_v7 id). A version whose id carries no time is fetched. Nothing is fetched,
so there is no payload to store (rule 3); the text is not part of a bill snapshot, so publishing
it moves no `content_hash` or `changed_at` (rule 4) and records no event (rule 5).

The lookup reads `core.bill_versions` by URL (index `bill_versions_url`) and the payload's
`ingest.raw_objects` row by URL (index `raw_objects_url`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from kestrel_ingest.text.pdf_lines import BillText, PrintedLine

# The other version's file must have been fetched no more than this long before this version
# appeared.
REUSE_WINDOW = timedelta(days=1)


class TextReader(Protocol):
    def get(self, key: str) -> bytes: ...


@dataclass(frozen=True)
class Donor:
    """Another version's text, read from the same URL."""

    version_id: str
    text_key: str
    source_key: str  # the payload the text was read from (its pdf_object_key)
    page_count: int | None  # None for an HTML page or a Word file (decision 0091)
    ocr: bool

    @property
    def is_pdf(self) -> bool:
        return self.page_count is not None


def _appeared(version_id: str) -> str:
    """SQL for the time in a uuid_v7 id (its first 48 bits, in milliseconds), or null for an id
    of another version. Postgres 17's uuid_extract_timestamp reads only version 1."""
    return (
        f"case when substr({version_id}::text, 15, 1) = '7' then to_timestamp(('x' ||"
        f" substr(replace({version_id}::text, '-', ''), 1, 12))::bit(48)::bigint / 1000.0) end"
    )


def donor_join(version_id: str, url: str) -> str:
    """A `left join lateral` that adds the columns d.id, d.text_object_key, d.pdf_object_key,
    d.page_count and d.text_from_ocr of the donor of the version `version_id` at `url` (SQL
    expressions), or nulls. It takes one parameter, the reuse window as an interval."""
    return (
        " left join lateral (select d.id, d.text_object_key, d.pdf_object_key, d.page_count,"
        " d.text_from_ocr from core.bill_versions d"
        f" where d.url = {url} and d.id <> {version_id} and d.text_object_key is not null"
        " and d.pdf_object_key is not null and exists (select 1 from ingest.raw_objects r"
        f" where r.url = {url} and r.source = 'bill-text' and r.http_status = 200"
        " and r.object_key = d.pdf_object_key"
        f" and r.fetched_at >= {_appeared(version_id)} - %s::interval)"
        " order by d.id desc limit 1) d on true"
    )


def donor_of(row: Sequence[Any]) -> Donor | None:
    """The donor from the five columns `donor_join` adds, in its order."""
    if row[0] is None:
        return None
    return Donor(
        str(row[0]),
        str(row[1]),
        str(row[2]),
        None if row[3] is None else int(row[3]),
        bool(row[4]),
    )


def donors(cur: Any, versions: Sequence[tuple[str, str]]) -> dict[str, Donor]:
    """The donor of each (version id, URL) that has one, in one statement."""
    if not versions:
        return {}
    cur.execute(
        "select x.id::text, d.id, d.text_object_key, d.pdf_object_key, d.page_count,"
        " d.text_from_ocr from unnest(%s::uuid[], %s::text[]) x(id, url)"
        + donor_join("x.id", "x.url")
        + " where d.id is not null",
        ([v for v, _ in versions], [u for _, u in versions], REUSE_WINDOW),
    )
    out: dict[str, Donor] = {}
    for r in cur.fetchall():
        donor = donor_of(r[1:])
        if donor is not None:
            out[str(r[0])] = donor
    return out


def donor_texts(
    cur: Any, store: TextReader, wanted: Sequence[Donor]
) -> dict[str, BillText | Exception]:
    """Each donor's text with its printed lines, by donor version id: one read of the line maps
    and one object read per text. A text that cannot be read is its error."""
    ids = sorted({d.version_id for d in wanted})
    if not ids:
        return {}
    cur.execute(
        "select version_id::text, pages, lines, char_starts, char_ends"
        " from core.bill_version_line_maps where version_id = any(%s::uuid[])",
        (ids,),
    )
    maps = {str(r[0]): r[1:] for r in cur.fetchall()}
    out: dict[str, BillText | Exception] = {}
    for d in wanted:
        if d.version_id in out:
            continue
        try:
            text = store.get(d.text_key).decode("utf-8")
        except Exception as e:  # noqa: BLE001 - this text's error, for its own job
            out[d.version_id] = e
            continue
        lines: tuple[PrintedLine, ...] = ()
        if d.version_id in maps:
            lines = tuple(
                PrintedLine(int(p), int(n), text[int(a) : int(b)], int(a), int(b))
                for p, n, a, b in zip(*maps[d.version_id], strict=True)
            )
        out[d.version_id] = BillText(text, lines, d.page_count, d.ocr)
    return out
