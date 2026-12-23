"""Source-adapter interface (ADR-0002).

Each adapter harvests one portal via that portal's native incremental mechanism,
yields canonical OCDS 1.1.x releases, and knows how to build the public notice URL.
Adapter isolation (ADR-0004): one adapter failing must not affect the others.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from typing import Any

from ..canonical import content_hash
from ..http_client import get_json

MIN_PAGE_LIMIT = 10


def walk_packages(first_url: Callable[[int], str], limit: int, **http) -> Iterator[dict[str, Any]]:
    """Follow `links.next` until it is absent, yielding each release once.

    FTS can serve a page whose `next` is that same page (31 March 2026 at limit=100), which
    looped until the job timed out. Page boundaries move with the limit, so restart smaller,
    and fail rather than return a partial window.
    """
    yielded: set[str] = set()
    while True:
        url, visited = first_url(limit), set()
        while url and url not in visited:
            visited.add(url)
            pkg = get_json(url, **http)
            for release in pkg.get("releases", []) or []:
                digest = content_hash(release)
                if digest not in yielded:
                    yielded.add(digest)
                    yield release
            links = pkg.get("links")
            nxt = links.get("next") if isinstance(links, dict) else None
            url = nxt if isinstance(nxt, str) and nxt else None
        if not url:
            return
        if limit // 2 < MIN_PAGE_LIMIT:
            raise RuntimeError(f"pagination loops at every page size: {url}")
        limit //= 2
        print(f"pagination loop, restarting with limit={limit}: {url}", flush=True)


class Adapter(ABC):
    #: canonical source key (config.SOURCE_*)
    key: str

    @abstractmethod
    def iter_releases(self, window_from: str, window_to: str) -> Iterator[dict[str, Any]]:
        """Yield OCDS releases updated within [window_from, window_to].

        Dates are 'YYYY-MM-DDTHH:MM:SS' (no offset). Implementations handle their
        own pagination and backoff and must be safely resumable per window.
        """
        raise NotImplementedError

    @abstractmethod
    def notice_url(self, release: dict[str, Any]) -> str:
        """Canonical public URL for the notice this release corresponds to."""
        raise NotImplementedError

    @abstractmethod
    def notice_type(self, release: dict[str, Any]) -> str | None:
        """Source notice/form code (UK4, F02, ...) if discoverable, for regime derivation."""
        raise NotImplementedError
