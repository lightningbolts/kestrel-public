"""The normalizer for executive orders: the only writer of core.executive_orders (rule 2).

Each order is keyed by jurisdiction and number. `content_hash` is SHA-256 of the order's content
fields as canonical JSON (spec section 5, step 3); fetch metadata stays out. A snapshot whose hash
matches the stored row writes nothing (rule 4), so a run that finds no change leaves the table
as it was. Orders are never deleted: an order missing from one read of a list (the Washington
table can shift while it is paged) stays as it was.

Orders write no core.bill_events: an event belongs to a bill. A new order, and one whose status
changed, write one core.follow_events row for those who follow the issuer (K-1069, decision 0933).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import date
from typing import Any, Literal

from kestrel_ingest.follow_events import record_order
from kestrel_ingest.orders.snapshot import OrderSnap

CONTENT = (
    "number",
    "title",
    "signed_on",
    "issued_by",
    "status",
    "order_type",
    "source_status",
    "notes",
    "published_on",
    "citation",
    "source_url",
    "text_url",
    "full_text",
)

Outcome = Literal["added", "changed", "unchanged"]


def content_hash(fields: dict[str, Any]) -> bytes:
    canon = {k: (None if fields.get(k) is None else str(fields[k])) for k in CONTENT}
    # The default type stays out of the hash, so every order stored before order_type existed
    # keeps its hash and its changed_at (rule 4); any other type is part of it.
    if canon.get("order_type") in (None, "executive_order"):
        canon.pop("order_type", None)
    return hashlib.sha256(
        json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()
    ).digest()


def _stored(conn: Any, where: str, args: tuple[Any, ...]) -> dict[str, Any] | None:
    cur = conn.cursor()
    cur.execute(
        f"select id, {', '.join(CONTENT)}, content_hash from core.executive_orders where {where}"
        " for update",
        args,
    )
    row = cur.fetchone()
    if row is None:
        return None
    names = ("id", *CONTENT, "content_hash")
    return dict(zip(names, row, strict=True))


def preload_existing(
    conn: Any, jurisdiction_id: str, numbers: list[str]
) -> dict[str, tuple[bytes, str | None, str | None]]:
    """Preload (content_hash, text_url, full_text) for listed order numbers in one query."""
    if not numbers:
        return {}
    cur = conn.cursor()
    cur.execute(
        "select number, content_hash, text_url, full_text from core.executive_orders"
        " where jurisdiction_id = %s and number = any(%s)",
        (jurisdiction_id, numbers),
    )
    return {
        str(num): (bytes(digest), text_url, full_text)
        for num, digest, text_url, full_text in cur.fetchall()
    }


def upsert(
    conn: Any, jurisdiction_id: str, snap: OrderSnap, raw_object_id: int, run_id: int
) -> Outcome:
    """Write one listed order if it is new or its content changed."""
    row = _stored(conn, "jurisdiction_id = %s and number = %s", (jurisdiction_id, snap.number))
    fields: dict[str, Any] = asdict(snap)
    # The text stays while it is read from the same place; a new text_url makes it due again.
    fields["full_text"] = row["full_text"] if row and row["text_url"] == snap.text_url else None
    digest = content_hash(fields)
    if row is not None and bytes(row["content_hash"]) == digest:
        return "unchanged"
    cols = [c for c in CONTENT if c != "number"]
    values = [fields[c] for c in cols]
    cur = conn.cursor()
    if row is None:
        cur.execute(
            "insert into core.executive_orders (jurisdiction_id, number, "
            + ", ".join(cols)
            + ", content_hash, changed_at, raw_object_id, last_run_id) values (%s, %s, "
            + ", ".join(["%s"] * len(cols))
            + ", %s, now(), %s, %s) returning id::text",
            (jurisdiction_id, snap.number, *values, digest, raw_object_id, run_id),
        )
        new_id = cur.fetchone()[0]
        record_order(
            cur, jurisdiction_id, new_id, snap.number, snap.signed_on, snap.status, None, run_id
        )
        return "added"
    cur.execute(
        "update core.executive_orders set "
        # SET reads the old row, so this compares the stored text_url with the new one.
        "text_fetched_at = case when text_url is distinct from %s then null"
        " else text_fetched_at end, "
        + ", ".join(f"{c} = %s" for c in cols)
        + ", content_hash = %s, changed_at = now(), raw_object_id = %s, last_run_id = %s"
        " where id = %s",
        (snap.text_url, *values, digest, raw_object_id, run_id, row["id"]),
    )
    if row["status"] != snap.status:
        record_order(
            cur, jurisdiction_id, str(row["id"]), snap.number, snap.signed_on, snap.status,
            row["status"], run_id,
        )  # fmt: skip
    return "changed"


def due_texts(conn: Any, jurisdiction_id: str, limit: int) -> list[tuple[str, str]]:
    """(id, text_url) of orders whose text has not been read from their current text_url,
    newest first."""
    if limit <= 0:
        return []
    cur = conn.cursor()
    cur.execute(
        "select id::text, text_url from core.executive_orders"
        " where jurisdiction_id = %s and text_url is not null and text_fetched_at is null"
        " order by signed_on desc, number desc limit %s",
        (jurisdiction_id, limit),
    )
    return [(r[0], r[1]) for r in cur.fetchall()]


def stored_signed_on(conn: Any, jurisdiction_id: str, number: str) -> date | None:
    """An order's stored signed date, or None when it is not stored yet.

    Michigan, Louisiana, Nevada, and New Mexico print no date on their lists, so each loader reads
    the date from the order's own document the first time and reuses the stored date on later
    runs (K-566, decision 0604; K-570, decision 0608).
    """
    cur = conn.cursor()
    cur.execute(
        "select signed_on from core.executive_orders where jurisdiction_id = %s and number = %s",
        (jurisdiction_id, number),
    )
    row = cur.fetchone()
    return None if row is None else row[0]


def order_id(conn: Any, jurisdiction_id: str, number: str) -> str | None:
    """An order's id, for a loader that read its text while learning its date."""
    cur = conn.cursor()
    cur.execute(
        "select id::text from core.executive_orders where jurisdiction_id = %s and number = %s",
        (jurisdiction_id, number),
    )
    row = cur.fetchone()
    return None if row is None else row[0]


def set_text(conn: Any, order_id: str, text: str | None, run_id: int) -> Outcome:
    """Store an order's full text (None: the file has no text layer). Marks the text read."""
    row = _stored(conn, "id = %s", (order_id,))
    if row is None:
        return "unchanged"
    fields = dict(row, full_text=text)
    digest = content_hash(fields)
    cur = conn.cursor()
    if bytes(row["content_hash"]) == digest:
        cur.execute(
            "update core.executive_orders set text_fetched_at = now() where id = %s", (order_id,)
        )
        return "unchanged"
    cur.execute(
        "update core.executive_orders set full_text = %s, text_fetched_at = now(),"
        " content_hash = %s, changed_at = now(), last_run_id = %s where id = %s",
        (text, digest, run_id, order_id),
    )
    return "changed"
