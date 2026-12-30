"""Read the California Legislature's pubinfo zips (downloads.leginfo.legislature.ca.gov).

Each zip holds one `<TABLE>.dat` file per table, in the form the Legislature's own MySQL load
scripts read (`pubinfo_load.zip`): fields end at a tab, records at a newline, text fields are
enclosed in backticks, a backslash escapes the next character, and `NULL` is a null. Large
columns (bill XML, analyses) sit in `<TABLE>_<n>.lob` files that the `.dat` row names. Only a
version's bill XML is read, by `text.py` (K-184); the analyses are not.

`TABLES` lists the tables the adapter reads and their columns, in file order, from the load
scripts. Every value comes back as text or None, exactly as the file has it.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable

TABLES: dict[str, tuple[str, ...]] = {
    "BILL_TBL": (
        "bill_id",
        "session_year",
        "session_num",
        "measure_type",
        "measure_num",
        "measure_state",
        "chapter_year",
        "chapter_type",
        "chapter_session_num",
        "chapter_num",
        "latest_bill_version_id",
        "active_flg",
        "trans_uid",
        "trans_update",
        "current_location",
        "current_secondary_loc",
        "current_house",
        "current_status",
        "days_31st_in_print",
    ),
    "BILL_HISTORY_TBL": (
        "bill_id",
        "bill_history_id",
        "action_date",
        "action",
        "trans_uid",
        "trans_update_dt",
        "action_sequence",
        "action_code",
        "action_status",
        "primary_location",
        "secondary_location",
        "ternary_location",
        "end_status",
    ),
    "BILL_VERSION_TBL": (
        "bill_version_id",
        "bill_id",
        "version_num",
        "bill_version_action_date",
        "bill_version_action",
        "request_num",
        "subject",
        "vote_required",
        "appropriation",
        "fiscal_committee",
        "local_program",
        "substantive_changes",
        "urgency",
        "taxlevy",
        "bill_xml",  # the .lob file holding the version's XML, read by text.py
        "active_flg",
        "trans_uid",
        "trans_update",
    ),
    "BILL_VERSION_AUTHORS_TBL": (
        "bill_version_id",
        "type",
        "house",
        "name",
        "contribution",
        "committee_members",
        "active_flg",
        "trans_uid",
        "trans_update",
        "primary_author_flg",
    ),
    "BILL_SUMMARY_VOTE_TBL": (
        "bill_id",
        "location_code",
        "vote_date_time",
        "vote_date_seq",
        "motion_id",
        "ayes",
        "noes",
        "abstain",
        "vote_result",
        "trans_uid",
        "trans_update",
        "file_item_num",
        "file_location",
        "display_lines",
        "session_date",
    ),
    "BILL_DETAIL_VOTE_TBL": (
        "bill_id",
        "location_code",
        "legislator_name",
        "vote_date_time",
        "vote_date_seq",
        "vote_code",
        "motion_id",
        "trans_uid",
        "trans_update",
        "member_order",
        "session_date",
        "speaker",
    ),
    "BILL_MOTION_TBL": ("motion_id", "motion_text", "trans_uid", "trans_update"),
    "COMMITTEE_HEARING_TBL": (
        "bill_id",
        "committee_type",
        "committee_nr",
        "hearing_date",
        "location_code",
        "trans_uid",
        "trans_update_date",
    ),
    "COMMITTEE_AGENDA_TBL": (
        "committee_code",
        "committee_desc",
        "agenda_date",
        "agenda_time",
        "line1",
        "line2",
        "line3",
        "building_type",
        "room_num",
    ),
    "LOCATION_CODE_TBL": (
        "session_year",
        "location_code",
        "location_type",
        "consent_calendar_code",
        "description",
        "long_description",
        "active_flg",
        "trans_uid",
        "trans_update",
        "inactive_file_flg",
    ),
}

Row = dict[str, str | None]

# One field: a backtick-enclosed text (a backtick inside it is one not followed by a tab, a
# newline, or the end), or a bare value up to the next tab or newline.
_FIELD = re.compile(r"`((?:[^`\\]|\\.|`(?!\t|\n|\Z))*)`(?=\t|\n|\Z)|([^\t\n]*)", re.S)
_ESCAPE = re.compile(r"\\(.)", re.S)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "Z": "\x1a"}


class BadPubinfo(ValueError):
    """A file whose rows do not have the table's columns: the shape changed (decision 0149,
    section 1, rule 9). The run stops instead of writing bad rows."""


def _unescape(text: str) -> str:
    if "\\" not in text:
        return text
    return _ESCAPE.sub(lambda m: _ESCAPES.get(m[1], m[1]), text)


def records(text: str) -> list[list[str | None]]:
    out: list[list[str | None]] = []
    row: list[str | None] = []
    pos, end = 0, len(text)
    while pos < end:
        m = _FIELD.match(text, pos)
        assert m is not None  # the bare branch matches the empty string
        if m.group(1) is not None:
            row.append(_unescape(m.group(1)))
        else:
            bare = m.group(2).rstrip("\r")
            row.append(None if bare in ("NULL", "\\N") else bare)
        pos = m.end()
        if pos >= end:
            break
        sep = text[pos]
        pos += 1
        if sep == "\n":
            out.append(row)
            row = []
    if row != [] and row != [None] and row != [""]:
        out.append(row)
    return out


def read_table(body: bytes, table: str) -> list[Row]:
    columns = TABLES[table]
    rows: list[Row] = []
    for n, values in enumerate(records(body.decode("utf-8", errors="replace")), 1):
        if len(values) != len(columns):
            raise BadPubinfo(f"{table}.dat row {n}: {len(values)} fields, expected {len(columns)}")
        rows.append(dict(zip(columns, values, strict=True)))
    return rows


def read_zip(body: bytes, tables: Iterable[str] = TABLES) -> dict[str, list[Row]]:
    """Every table in TABLES (or the named ones) that the zip holds. A table the zip lacks is
    absent (an incremental zip holds only the tables that changed)."""
    out: dict[str, list[Row]] = {}
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = {n.upper(): n for n in z.namelist()}
        for table in tables:
            name = names.get(f"{table}.DAT")
            if name is not None:
                out[table] = read_table(z.read(name), table)
    return out
