"""This host's copy of each feed's cursor (K-1132, decision 0951).

A copy is only ever used when its MD5 is the one the database computes for the stored cursor at that
moment, so a missing, old, damaged, or foreign file costs one full read and nothing else. The copy
is the text Postgres prints for the jsonb value. `jsonb_text` writes the same text for a value just
saved; where it does not (a number Postgres prints another way), the next start reads it once more.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def _folder() -> Path:
    set_to = os.environ.get("KESTREL_CURSOR_COPIES")
    return Path(set_to) if set_to else Path.home() / ".cache" / "kestrel" / "cursors"


def _path(adapter: str, jurisdiction_id: str) -> Path:
    name = hashlib.sha256(f"{adapter}\0{jurisdiction_id}".encode()).hexdigest()[:32]
    return _folder() / f"{name}.json"


def checksum(text: str) -> str:
    """What `md5(text)` gives in the database (UTF-8)."""
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


def read(adapter: str, jurisdiction_id: str) -> str | None:
    try:
        return _path(adapter, jurisdiction_id).read_bytes().decode()
    except (OSError, RuntimeError, UnicodeDecodeError):
        return None


def write(adapter: str, jurisdiction_id: str, text: str) -> None:
    """Replace the copy in one step. A host that cannot keep one works without it."""
    with contextlib.suppress(OSError, RuntimeError):
        path = _path(adapter, jurisdiction_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(text.encode())
            os.replace(temp, path)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(temp)
            raise


def jsonb_text(value: Any) -> str:
    """`value` as Postgres prints it from jsonb: keys by length in bytes, then by byte."""

    def order(v: Any) -> Any:
        if isinstance(v, dict):
            keyed = ((str(k), order(x)) for k, x in v.items())
            return dict(sorted(keyed, key=lambda kv: (len(kv[0].encode()), kv[0].encode())))
        if isinstance(v, list | tuple):
            return [order(x) for x in v]
        return v

    return json.dumps(order(value), ensure_ascii=False)
