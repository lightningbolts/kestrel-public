"""The normalizer for fiscal notes: the only writer of core.fiscal_note_packages and
core.fiscal_notes (rule 2, decision 0112).

A package row is keyed by OFM's packageId. `content_hash` is SHA-256 of the listed fields as
canonical JSON; a listing whose hash matches the stored row writes nothing (rule 4). A package
that leaves a complete list gets removed_at, and gets it cleared if it comes back.

A package's agency notes are written once its PDF is read: one core.fiscal_notes row per note
page. They replace the package's earlier rows only when they differ, so a re-parse that finds
the same notes writes nothing.

The fiscal_note.added event goes through pipeline/commit.py (rule 26); live.py decides when.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Literal

from kestrel_ingest.fiscal.listing import Package
from kestrel_ingest.fiscal.pdf import AgencyNote, PackageNotes

WA = "ocd-jurisdiction/country:us/state:wa/government"

Outcome = Literal["added", "changed", "unchanged"]
PackageStatus = Literal["parsed", "needs_review", "failed"]
_CENT = Decimal("0.01")


def session_identifier(biennium: str) -> str:
    """core.sessions.identifier for an OFM biennium: '2025-26' -> '2025-2026'."""
    start = int(biennium[:4])
    return f"{start}-{start + 1}"


def find_bill(cur: Any, pkg: Package) -> tuple[str, str | None] | None:
    """(bill id, version id) for a package, or None when the bill is not stored. A proposed
    substitute is not a version yet, so its note links to no version."""
    cur.execute(
        "select b.id::text, v.id::text from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " left join core.bill_versions v on v.bill_id = b.id and v.source_version_key = %s"
        "  and not %s"
        " where b.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        "  and b.base_number = %s",
        (
            pkg.version_key,
            pkg.proposed,
            WA,
            session_identifier(pkg.biennium),
            pkg.bill_type,
            pkg.number,
        ),
    )
    row = cur.fetchone()
    return None if row is None else (row[0], row[1])


def _fields(pkg: Package, bill_id: str, version_id: str | None) -> dict[str, Any]:
    return {
        "bill_id": bill_id,
        "version_id": version_id,
        "version_key": pkg.version_key,
        "proposed": pkg.proposed,
        "amendment": pkg.amendment,
        "status": pkg.status,
        "title": pkg.title,
        "published_on": pkg.published_on.isoformat(),
        "source_url": pkg.url,
    }


def content_hash(fields: dict[str, Any]) -> bytes:
    return hashlib.sha256(
        json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    ).digest()


def upsert_package(
    cur: Any,
    pkg: Package,
    bill_id: str,
    version_id: str | None,
    raw_object_id: int,
    run_id: int,
) -> Outcome:
    """Write one listed package if it is new, changed, or back on the list."""
    fields = _fields(pkg, bill_id, version_id)
    digest = content_hash(fields)
    cur.execute(
        "select content_hash, removed_at is not null from core.fiscal_note_packages"
        " where package_id = %s for update",
        (pkg.package_id,),
    )
    row = cur.fetchone()
    if row is not None and bytes(row[0]) == digest and not row[1]:
        return "unchanged"
    values = (
        bill_id,
        version_id,
        pkg.version_key,
        pkg.proposed,
        pkg.amendment,
        pkg.status,
        pkg.title,
        pkg.published_on,
        pkg.url,
        digest,
        raw_object_id,
        run_id,
    )
    if row is None:
        cur.execute(
            "insert into core.fiscal_note_packages (bill_id, version_id, version_key, proposed,"
            " amendment, status, title, published_on, source_url, content_hash, raw_object_id,"
            " last_run_id, package_id, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())",
            (*values, pkg.package_id),
        )
        return "added"
    changed = bytes(row[0]) != digest
    cur.execute(
        "update core.fiscal_note_packages set bill_id = %s, version_id = %s, version_key = %s,"
        " proposed = %s, amendment = %s, status = %s, title = %s, published_on = %s,"
        " source_url = %s, content_hash = %s, raw_object_id = %s, last_run_id = %s,"
        " removed_at = null,"
        " changed_at = case when %s then now() else changed_at end"
        " where package_id = %s",
        (*values, changed, pkg.package_id),
    )
    if changed:  # the notes follow the package's bill and version
        cur.execute(
            "update core.fiscal_notes set bill_id = %s, version_id = %s, published_on = %s"
            " where package_id = %s",
            (bill_id, version_id, pkg.published_on, pkg.package_id),
        )
    return "changed"


def mark_removed(cur: Any, biennium: str, listed: list[int], run_id: int) -> int:
    """Mark the biennium's stored packages that a complete list no longer has. Returns how many."""
    cur.execute(
        "update core.fiscal_note_packages p set removed_at = now(), last_run_id = %s"
        " from core.bills b join core.sessions s on s.id = b.session_id"
        " where p.bill_id = b.id and b.jurisdiction_id = %s and s.identifier = %s"
        "  and p.removed_at is null and not (p.package_id = any(%s::integer[]))",
        (run_id, WA, session_identifier(biennium), listed),
    )
    return int(cur.rowcount or 0)


def due_pdfs(cur: Any, biennium: str, limit: int) -> list[tuple[int, str]]:
    """(package id, PDF URL) of the biennium's listed packages whose PDF is not read yet,
    newest first."""
    if limit <= 0:
        return []
    cur.execute(
        "select p.package_id, p.source_url from core.fiscal_note_packages p"
        " join core.bills b on b.id = p.bill_id join core.sessions s on s.id = b.session_id"
        " where p.parse_status = 'pending' and p.removed_at is null"
        "  and b.jurisdiction_id = %s and s.identifier = %s"
        " order by p.package_id desc limit %s",
        (WA, session_identifier(biennium), limit),
    )
    return [(int(r[0]), str(r[1])) for r in cur.fetchall()]


def stored_pdfs(cur: Any, limit: int) -> list[tuple[int, int]]:
    """(package id, raw object id) of packages whose PDF was read, newest first: a re-parse
    reads them from object storage, with no new fetch (rule 3)."""
    cur.execute(
        "select package_id, pdf_raw_object_id from core.fiscal_note_packages"
        " where pdf_raw_object_id is not null and source = 'wa-ofm'"
        " order by package_id desc limit %s",
        (limit,),
    )
    return [(int(r[0]), int(r[1])) for r in cur.fetchall()]


def package_status(notes: PackageNotes) -> PackageStatus:
    if notes.problem or not notes.notes:
        return "failed"
    if all(n.parse_status == "parsed" for n in notes.notes):
        return "parsed"
    return "needs_review"


def _row(note: AgencyNote) -> tuple[Any, ...]:
    """The stored fields of one note, in a form that compares with what the database returns."""
    amounts = json.dumps(note.amounts, sort_keys=True)
    fte = None if note.fte is None else str(note.fte.quantize(_CENT))
    return (
        note.page,
        note.agency or f"Unnamed agency, page {note.page}",
        note.agency_code,
        note.form,
        note.impact,
        amounts,
        fte,
        note.local_impact,
        note.parse_status,
    )


def _stored_rows(cur: Any, package_id: int) -> list[tuple[Any, ...]]:
    cur.execute(
        "select page, agency, agency_code, form, impact, amounts::text, fte::text, local_impact,"
        " parse_status from core.fiscal_notes where package_id = %s order by page",
        (package_id,),
    )
    out = []
    for r in cur.fetchall():
        amounts = json.dumps(json.loads(r[5]), sort_keys=True)
        out.append((r[0], r[1], r[2], r[3], r[4], amounts, r[6], r[7], r[8]))
    return out


def set_notes(
    cur: Any,
    package_id: int,
    notes: PackageNotes,
    pdf_raw_object_id: int,
    object_key: str,
    run_id: int,
    *,
    anchor: bool = True,
) -> PackageStatus:
    """Store the agency notes read from a package's PDF, and the package's parse status.
    `anchor` adds the note's page to its link (a PDF); an HTML note links to the page itself. A
    note whose package prints no date takes the day the package was first seen."""
    status = package_status(notes)
    rows = sorted((_row(n) for n in notes.notes), key=lambda r: r[0])
    if _stored_rows(cur, package_id) != rows:
        cur.execute("delete from core.fiscal_notes where package_id = %s", (package_id,))
        for page, agency, code, form, impact, amounts, fte, local, parse in rows:
            cur.execute(
                "insert into core.fiscal_notes (bill_id, version_id, agency, published_on,"
                " amounts, fte, local_impact, source_url, object_key, parse_status, package_id,"
                " page, agency_code, form, impact)"
                " select bill_id, version_id, %s, coalesce(published_on, first_seen_at::date),"
                " %s::jsonb, %s::numeric, %s,"
                " source_url || case when %s then '#page=' || %s else '' end,"
                " %s, %s, package_id, %s, %s, %s, %s"
                " from core.fiscal_note_packages where package_id = %s",
                (
                    agency,
                    amounts,
                    fte,
                    local,
                    anchor,
                    str(page),
                    object_key,
                    parse,
                    page,
                    code,
                    form,
                    impact,
                    package_id,
                ),
            )
    cur.execute(
        "update core.fiscal_note_packages set parse_status = %s, parsed_at = now(),"
        " pdf_raw_object_id = %s, last_run_id = %s where package_id = %s",
        (status, pdf_raw_object_id, run_id, package_id),
    )
    return status


def set_failed(cur: Any, package_id: int, run_id: int) -> None:
    """The PDF could not be fetched for good (a 404): the package shows as not parsed."""
    cur.execute(
        "update core.fiscal_note_packages set parse_status = 'failed', parsed_at = now(),"
        " last_run_id = %s where package_id = %s",
        (run_id, package_id),
    )


# --- Other legislatures (K-224, decision 0301) ---------------------------------------------------


def find_state_bill(
    cur: Any, jurisdiction: str, session: str, bill_type: str, number: int
) -> str | None:
    """The stored bill's id, by its key (rule 6), or None."""
    cur.execute(
        "select b.id::text from core.bills b join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        "  and b.base_number = %s",
        (jurisdiction, session, bill_type, number),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def upsert_source_package(
    cur: Any,
    *,
    source: str,
    source_key: str,
    bill_id: str,
    version_key: str,
    title: str,
    published_on: Any,
    url: str,
    raw_object_id: int | None,
    run_id: int,
) -> tuple[int, Outcome]:
    """Write one note of another legislature as a package keyed by (source, source_key), with an
    id from core.fiscal_note_package_ids. A note whose fields hash the same writes nothing
    (rule 4). Returns (package id, outcome); a changed note is parsed again (parse_status
    pending)."""
    fields = {
        "source": source,
        "source_key": source_key,
        "bill_id": bill_id,
        "version_key": version_key,
        "title": title,
        "published_on": None if published_on is None else published_on.isoformat(),
        "source_url": url,
    }
    digest = content_hash(fields)
    cur.execute(
        "select package_id, content_hash, removed_at is not null from core.fiscal_note_packages"
        " where source = %s and source_key = %s for update",
        (source, source_key),
    )
    row = cur.fetchone()
    values = (bill_id, version_key, title, published_on, url, digest, raw_object_id, run_id)
    if row is None:
        cur.execute(
            "insert into core.fiscal_note_packages (package_id, bill_id, version_key, proposed,"
            " status, title, published_on, source_url, content_hash, raw_object_id,"
            " last_run_id, source, source_key, changed_at)"
            " values (nextval('core.fiscal_note_package_ids'), %s, %s, false, 'published', %s,"
            " %s, %s, %s, %s, %s, %s, %s, now()) returning package_id",
            (*values, source, source_key),
        )
        return int(cur.fetchone()[0]), "added"
    package_id = int(row[0])
    if bytes(row[1]) == digest and not row[2]:
        return package_id, "unchanged"
    changed = bytes(row[1]) != digest
    cur.execute(
        "update core.fiscal_note_packages set bill_id = %s, version_key = %s, title = %s,"
        " published_on = %s, source_url = %s, content_hash = %s, raw_object_id = %s,"
        " last_run_id = %s, removed_at = null,"
        " parse_status = case when %s then 'pending' else parse_status end,"
        " changed_at = case when %s then now() else changed_at end"
        " where package_id = %s",
        (*values, changed, changed, package_id),
    )
    if changed:
        cur.execute(
            "update core.fiscal_notes n set bill_id = p.bill_id,"
            " published_on = coalesce(p.published_on, p.first_seen_at::date)"
            " from core.fiscal_note_packages p where p.package_id = n.package_id"
            " and n.package_id = %s",
            (package_id,),
        )
    return package_id, "changed"


def set_link_only(cur: Any, package_id: int, run_id: int) -> None:
    """A note Kestrel links to but does not read (decision 0301)."""
    cur.execute(
        "update core.fiscal_note_packages set parse_status = 'link_only', parsed_at = now(),"
        " last_run_id = %s where package_id = %s",
        (run_id, package_id),
    )


def mark_links_removed(
    cur: Any, bill_id: Any, sources: Sequence[str], keep: Sequence[str], run_id: int
) -> int:
    """Mark removed the bill's notes from these offices that its source no longer names (the
    bill adapters' links, decision 0517), and return how many. A note named again is restored by
    upsert_source_package."""
    cur.execute(
        "update core.fiscal_note_packages set removed_at = now(), last_run_id = %s"
        " where bill_id = %s and source = any(%s) and removed_at is null"
        " and not (source_key = any(%s))",
        (run_id, bill_id, list(sources), list(keep)),
    )
    return int(cur.rowcount or 0)


def last_checked(cur: Any, urls: list[str]) -> dict[str, Any]:
    """When each URL was last fetched, from ingest.raw_objects (index on url, fetched_at)."""
    if not urls:
        return {}
    cur.execute(
        "select url, max(fetched_at) from ingest.raw_objects where url = any(%s::text[])"
        " group by url",
        (urls,),
    )
    return {str(u): t for u, t in cur.fetchall()}
