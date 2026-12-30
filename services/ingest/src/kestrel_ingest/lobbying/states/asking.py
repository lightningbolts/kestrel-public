"""Requests of one source in one run (K-1006, decision 0903).

A state's slices share a source and often its first page. An answer of 401, 403 or 429 is a
refusal: the client has already waited and asked again where the source said how long to wait, so
nothing more is asked in this run and every later slice fails without a request. A shared page
that failed for any reason is not asked for again in the run either."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest.lobbying.states.base import Fetched, Fetcher, SourceError

REFUSED = (401, 403, 429)


@dataclass
class Asking:
    _run: Any = None
    _refused: str = ""
    _shared: dict[str, Any] = field(default_factory=dict)  # by URL: what it held, or its failure

    def begin(self, fetch: Fetcher) -> None:
        """Before any request: a new run starts afresh, a refused one is over."""
        if self._run != fetch.run.id:
            self._run, self._refused, self._shared = fetch.run.id, "", {}
        if self._refused:
            raise SourceError(f"not asked: {self._refused}")

    def get(
        self, fetch: Fetcher, url: str, *, etag: str | None = None,
        last_modified: str | None = None, ok: tuple[int, ...] = (200,),
    ) -> Fetched:  # fmt: skip
        self.begin(fetch)
        got = fetch.get(url, etag=etag, last_modified=last_modified, ok=(*ok, *REFUSED))
        self.answered(url, got.status)
        return got

    def answered(self, url: str, status: int) -> None:
        """Take note of a refusal, of a request this class did not make too (a POST)."""
        if status in REFUSED:
            self._refused = f"{url}: HTTP {status}"
            raise SourceError(self._refused)

    def shared[T](self, fetch: Fetcher, url: str, parse: Callable[[str], T]) -> T:
        """A page every slice needs, read and parsed once a run, whether it worked or not."""
        self.begin(fetch)
        if url not in self._shared:
            try:
                self._shared[url] = parse(self.get(fetch, url).body.decode("utf-8", "replace"))
            except Exception as err:  # noqa: BLE001 - raised below, to this slice and the others
                self._shared[url] = err
        held = self._shared[url]
        if isinstance(held, Exception):
            raise SourceError(str(held)) from held
        return held  # type: ignore[no-any-return]
