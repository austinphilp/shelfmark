"""Book search and one-click Get for non-browser clients such as the MCP endpoint.

The web UI's Get button runs its orchestration in the browser: it searches every enabled
release source, picks the best release by the user's format preferences and swarm health,
and queues it. This module performs the same steps on the server so callers without the
frontend get the same choice.

KEEP IN SYNC: ``select_best_release`` and ``build_release_download_payload`` port
``src/frontend/src/utils/releaseRanking.ts`` (``selectBestRelease``) and
``src/frontend/src/utils/releasePayload.ts`` (``buildReleaseDownloadPayload``). A change to
either copy's ordering or payload fields must be made to the other as well.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from shelfmark.core.config import config as app_config
from shelfmark.core.logger import setup_logger
from shelfmark.core.release_search import (
    search_releases_across_sources,
    serialize_releases_for_book,
)
from shelfmark.core.utils import transform_cover_url

if TYPE_CHECKING:
    from collections.abc import Mapping

    from shelfmark.metadata_providers import BookMetadata

logger = setup_logger(__name__)

ContentType = Literal["ebook", "audiobook"]

_FORMAT_PREFERENCE_KEYS: dict[ContentType, str] = {
    "ebook": "BEST_RELEASE_FORMATS_EBOOK",
    "audiobook": "BEST_RELEASE_FORMATS_AUDIOBOOK",
}


class QuickGetError(Exception):
    """A search or Get that failed with a message safe to show the caller."""


@dataclass(frozen=True)
class Requester:
    """The Shelfmark user a search or download runs as."""

    user_id: int | None
    username: str | None


@dataclass(frozen=True)
class BookSummary:
    """One metadata search result. ``id`` is the value ``quick_get`` accepts."""

    id: str
    title: str
    author: str
    year: int | None


@dataclass(frozen=True)
class QueuedDownload:
    """The release Get chose and queued."""

    book_title: str
    release_title: str
    format: str | None
    size: str | None


def book_id_for(provider: str, provider_id: str) -> str:
    """Build the book id the web UI uses: ``<provider>:<provider_id>``."""
    return f"{provider}:{provider_id}"


def _author_text(book: BookMetadata) -> str:
    return ", ".join(book.authors) or "Unknown"


def search_books(
    query: str, content_type: ContentType, requester: Requester, *, limit: int = 10
) -> list[BookSummary]:
    """Search the metadata provider configured for ``content_type``."""
    from shelfmark.metadata_providers import MetadataSearchOptions, get_configured_provider

    provider = get_configured_provider(content_type=content_type, user_id=requester.user_id)
    if provider is None:
        msg = "No metadata provider configured. Enable one in Settings."
        raise QuickGetError(msg)
    if not provider.is_available():
        msg = f"{provider.display_name} is not available. Check configuration in Settings."
        raise QuickGetError(msg)

    result = provider.search_paginated(MetadataSearchOptions(query=query, limit=limit))
    return [
        BookSummary(
            id=book_id_for(book.provider, book.provider_id),
            title=book.title,
            author=_author_text(book),
            year=book.publish_year,
        )
        for book in result.books[:limit]
    ]


def _load_book(book_id: str) -> BookMetadata:
    from shelfmark.metadata_providers import (
        get_provider,
        get_provider_kwargs,
        is_provider_registered,
    )

    provider_name, separator, provider_id = book_id.partition(":")
    if not separator or not provider_name or not provider_id:
        msg = f"Invalid book id {book_id!r}; use an id returned by search"
        raise QuickGetError(msg)
    if not is_provider_registered(provider_name):
        msg = f"Unknown metadata provider: {provider_name}"
        raise QuickGetError(msg)

    provider = get_provider(provider_name, **get_provider_kwargs(provider_name))
    book = provider.get_book(provider_id)
    if book is None:
        msg = "Book not found in metadata provider"
        raise QuickGetError(msg)
    return book


def quick_get(book_id: str, content_type: ContentType, requester: Requester) -> QueuedDownload:
    """Search all enabled release sources, then queue the best release, as Get does.

    Runs with the requester's own format preferences. Request policy is not applied
    because the only caller acts as an admin, and the web UI skips policy for admins too.
    Unlike the web UI, which reuses the search result's title, the release search and
    the download's title and author come from the provider's full ``get_book`` record.
    """
    from shelfmark.download import orchestrator
    from shelfmark.release_sources import list_available_sources

    book = _load_book(book_id)
    sources = [source["name"] for source in list_available_sources() if source["enabled"]]
    if not sources:
        msg = "No release sources are enabled"
        raise QuickGetError(msg)

    _, releases, errors = search_releases_across_sources(
        sources, book, content_type=content_type, user_id=requester.user_id
    )
    preferences = app_config.get(
        _FORMAT_PREFERENCE_KEYS[content_type], [], user_id=requester.user_id
    )
    serialized = serialize_releases_for_book(releases, book, user_id=requester.user_id)
    best = select_best_release(serialized, preferences)
    if best is None:
        if serialized and not any(release.get("book_match") is True for release in serialized):
            msg = (
                f"No {content_type} release matches {book.title!r} by {_author_text(book)}; "
                f"skipped {len(serialized)} release(s) of other books, authors or languages"
            )
            if errors:
                msg += f" ({errors[0]})"
        else:
            msg = errors[0] if errors else f"No eligible {content_type} releases found"
        raise QuickGetError(msg)

    payload = build_release_download_payload(book, best, content_type)
    success, error = orchestrator.queue_release(
        payload, 0, user_id=requester.user_id, username=requester.username
    )
    if not success:
        raise QuickGetError(error or "Failed to queue release")

    logger.info("Get queued %s release %s for %s", best["source"], best["source_id"], book_id)
    return QueuedDownload(
        book_title=book.title,
        release_title=str(best.get("title") or ""),
        format=best.get("format"),
        size=best.get("size"),
    )


# --- Port of src/frontend/src/utils/releaseRanking.ts (keep in sync) ---


def _normalize_format(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized or None


def _release_formats(release: Mapping[str, Any]) -> list[str]:
    """Port of ``getReleaseFormats`` in releaseFormats.ts."""
    formats: list[str] = []
    extra = release.get("extra")
    extra_formats = extra.get("formats") if isinstance(extra, dict) else None
    candidates = [release.get("format")]
    candidates += extra_formats if isinstance(extra_formats, list) else [extra_formats]
    for candidate in candidates:
        normalized = _normalize_format(candidate)
        if normalized and normalized not in formats:
            formats.append(normalized)
    return formats


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _format_rank(
    release: Mapping[str, Any],
    enabled_ranks: dict[str, int],
    configured: set[str],
    fallback_rank: int,
) -> int | None:
    """Best enabled rank among the release's formats, or None when every format is disabled."""
    formats = _release_formats(release)
    best_rank = fallback_rank
    eligible = not formats
    for file_format in formats:
        if file_format in enabled_ranks:
            eligible = True
            best_rank = min(best_rank, enabled_ranks[file_format])
        elif file_format not in configured:
            eligible = True
    return best_rank if eligible else None


def _swarm(release: Mapping[str, Any]) -> tuple[float, float]:
    """``(seed_ratio, seeders)``, both -1 when the release has no usable swarm data."""
    seeders = _finite_number(release.get("seeders"))
    leechers = _finite_number(release.get("leechers"))
    if seeders is None or leechers is None or seeders < 0:
        return -1.0, -1.0
    leechers = max(0.0, leechers)
    if leechers == 0:
        return (math.inf if seeders > 0 else 0.0), seeders
    return seeders / leechers, seeders


def select_best_release(
    releases: list[dict[str, Any]], preferences: object
) -> dict[str, Any] | None:
    """Select the best eligible release by format preference, then torrent seed ratio.

    Only releases with ``book_match`` set to True are eligible (see
    ``serialize_releases_for_book``): ranking never looks at the title or author, so
    without that gate the best-seeded release of a same-titled book would win.

    Order: preferred format rank, higher seed ratio, more seeders, then source,
    source_id and title as a deterministic fallback. Formats missing from the
    preference list rank after every configured format; disabled formats are skipped.
    """
    preference_items = (
        [item for item in preferences if isinstance(item, dict)]
        if isinstance(preferences, list)
        else []
    )
    enabled_ranks: dict[str, int] = {}
    configured: set[str] = set()
    for index, item in enumerate(preference_items):
        normalized = _normalize_format(item.get("id"))
        if not normalized:
            continue
        configured.add(normalized)
        if item.get("enabled") is True and normalized not in enabled_ranks:
            enabled_ranks[normalized] = index
    fallback_rank = len(preference_items)

    best: dict[str, Any] | None = None
    best_key: tuple[Any, ...] | None = None
    for release in releases:
        if release.get("book_match") is not True:
            continue
        rank = _format_rank(release, enabled_ranks, configured, fallback_rank)
        if rank is None:
            continue
        seed_ratio, seeders = _swarm(release)
        # Known gap: the TS fallback uses ICU localeCompare, which Python cannot reproduce.
        # Casefolding first gets ordinary ids and titles right, but case-only differences
        # and punctuation can still order differently. That matters mostly for IRC
        # releases, which have no swarm data and are decided by their source_id.
        names = [str(release.get(k, "")) for k in ("source", "source_id", "title")]
        key = (rank, -seed_ratio, -seeders, *((n.casefold(), n) for n in names))
        if best_key is None or key < best_key:
            best, best_key = release, key
    return best


# --- Port of src/frontend/src/utils/releasePayload.ts (keep in sync) ---


def build_release_download_payload(
    book: BookMetadata, release: Mapping[str, Any], content_type: ContentType
) -> dict[str, Any]:
    """Build the ``/api/releases/download`` body the web UI sends for a metadata book."""
    extra = release.get("extra")
    downloads = extra.get("downloads") if isinstance(extra, dict) else None
    cover = (
        transform_cover_url(book.cover_url, f"{book.provider}_{book.provider_id}")
        if book.cover_url
        else None
    )
    payload = {
        "source": release.get("source"),
        "source_id": release.get("source_id"),
        "title": book.title,
        "author": _author_text(book),
        "year": str(book.publish_year) if book.publish_year is not None else None,
        "format": release.get("format"),
        "size": release.get("size"),
        "size_bytes": release.get("size_bytes"),
        "downloads": downloads if _finite_number(downloads) is not None else 0,
        "download_url": release.get("download_url"),
        "protocol": release.get("protocol"),
        "indexer": release.get("indexer"),
        "seeders": release.get("seeders"),
        "extra": release.get("extra"),
        "preview": cover,
        "content_type": content_type,
        "series_name": book.series_name,
        "series_position": book.series_position,
        "subtitle": book.subtitle,
        # From the release, never the book: book.language is the provider's
        # canonical edition, which would mislabel a translated release.
        "language": release.get("language"),
    }
    # The browser omits undefined fields and sends nulls; queue_release reads every field
    # with .get(), so dropping None here is equivalent to either.
    return {key: value for key, value in payload.items() if value is not None}
