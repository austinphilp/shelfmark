"""Shared release-search helpers.

Extracted from the ``/api/releases`` route so the same per-source search logic can
be reused outside the HTTP route (for example by background automation) without
going through Flask. Behaviour for the HTTP route is preserved: the route delegates
its inner per-source search to :func:`search_source_releases`.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from shelfmark.core import search_deadline
from shelfmark.core.logger import setup_logger
from shelfmark.core.redaction import redact_secrets
from shelfmark.core.search_plan import author_fallback_query, build_release_search_plan

if TYPE_CHECKING:
    from shelfmark.core.models import SearchFilters
    from shelfmark.metadata_providers import BookMetadata
    from shelfmark.release_sources import Release, ReleaseSource

logger = setup_logger(__name__)

# Mirror of main._OPERATIONAL_ERRORS so a misbehaving source can't crash a caller.
_OPERATIONAL_ERRORS = (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error)


def search_source_releases(
    source_name: str,
    search_book: BookMetadata,
    *,
    languages: list[str] | None = None,
    manual_query: str | None = None,
    indexers: list[str] | None = None,
    expand_search: bool = False,
    content_type: str = "ebook",
    source_filters: SearchFilters | None = None,
    user_id: int | None = None,
    include_error_detail: bool = True,
) -> tuple[ReleaseSource | None, list[Release], str | None]:
    """Search a single release source, returning any error instead of raising.

    Returns ``(source, releases, error_message)``. On failure ``source`` is ``None``
    and ``error_message`` describes the problem. ``user_id`` lets the search plan
    pick up that user's default languages when no explicit filter is given.
    ``include_error_detail=False`` keeps the text of an unexpected error out of the returned
    message, for callers that hand it to a non-admin. It is still logged in full. The message
    of a ``SourceUnavailableError`` is written for the user and is always kept.
    """
    from shelfmark.release_sources import SourceUnavailableError, get_source

    try:
        source = get_source(source_name)
    except ValueError:
        return None, [], f"Unknown source: {source_name}"

    try:
        plan = build_release_search_plan(
            search_book,
            languages=languages,
            manual_query=manual_query,
            indexers=indexers,
            source_filters=source_filters,
            user_id=user_id,
        )

        if plan.source_filters is not None:
            planned_query = plan.manual_query or plan.primary_query
            planned_query_type = "query"
        elif plan.manual_query:
            planned_query = plan.manual_query
            planned_query_type = "manual"
        elif not expand_search and plan.isbn_candidates:
            planned_query = plan.isbn_candidates[0]
            planned_query_type = "isbn"
        else:
            planned_query = plan.primary_query
            planned_query_type = "title_author"

        logger.debug(
            "Searching %s: %s='%s' (title='%s', authors=%s, expand=%s, content_type=%s)",
            source_name,
            planned_query_type,
            planned_query,
            search_book.title,
            search_book.authors,
            expand_search,
            content_type,
        )

        releases = source.search(
            search_book, plan, expand_search=expand_search, content_type=content_type
        )
    except (SourceUnavailableError, *_OPERATIONAL_ERRORS) as exc:
        logger.warning("Release search failed for source %s: %s", source_name, exc)
        if include_error_detail or isinstance(exc, SourceUnavailableError):
            return None, [], redact_secrets(f"{source_name}: {exc!s}")
        return None, [], f"{source_name}: search failed"
    else:
        return source, releases, None


def search_releases_across_sources(
    source_names: list[str],
    search_book: BookMetadata,
    *,
    budget: float | None = None,
    **search_kwargs: Any,
) -> tuple[dict[str, ReleaseSource], list[Release], list[str]]:
    """Search several sources in order under one shared wall-clock budget.

    Returns ``(source_instances, releases, errors)``. Sources not reached before the
    budget runs out are reported as errors instead of searched. ``search_kwargs`` are
    passed to :func:`search_source_releases` for every source. ``budget`` overrides the
    configured release search timeout, for a follow-up search that may only spend what
    an earlier one left.

    The budget exists because release search is synchronous and the bypass path it can
    reach used to take minutes per URL; a stuck search outlived every reverse proxy and
    surfaced as a 504 that blamed the proxy. Sharing one budget across sources keeps a
    stuck first source from spending the whole request. See issue #1276.
    """
    from shelfmark.download import warmup

    source_instances: dict[str, ReleaseSource] = {}
    releases: list[Release] = []
    errors: list[str] = []

    # A real search is under way, so a warm-up still sitting on its start-up delay
    # should stand down rather than queue its throwaway solve in front of this one.
    warmup.note_user_search()

    with search_deadline.search_deadline(budget):
        for index, source_name in enumerate(source_names):
            if search_deadline.expired():
                logger.warning("Release search budget spent; %s not searched", source_name)
                errors.append(f"{source_name}: {search_deadline.deadline_message()}")
                continue

            # Each source gets its own slice so a stuck one cannot spend the time the
            # sources after it need.
            with search_deadline.unit_deadline(waiting=len(source_names) - index - 1):
                source, source_releases, error = search_source_releases(
                    source_name, search_book, **search_kwargs
                )
            if source is not None:
                source_instances[source_name] = source
                releases.extend(source_releases)
            if error is not None:
                errors.append(error)

    return source_instances, releases, errors


def serialize_release(release: Release) -> dict[str, Any]:
    """Serialize a release for API clients, normalizing preview URLs."""
    from shelfmark.core.utils import transform_cover_url

    result = asdict(release)
    extra = result.get("extra")
    if isinstance(extra, dict):
        preview = extra.get("preview")
        if isinstance(preview, str) and preview:
            extra = dict(extra)
            extra["preview"] = transform_cover_url(preview, release.source_id)
            result["extra"] = extra

    return result


def serialize_releases_for_book(
    releases: list[Release], book: BookMetadata, *, user_id: int | None
) -> list[dict[str, Any]]:
    """Serialize a book's releases, marking each with ``book_match``.

    ``book_match`` is True only for a release that names this book by its author
    (``auto_download.release_names_book``). Get, in the web UI and in ``quick_get``,
    picks only among those, so a release that merely shares the title is never
    queued on its own: Release searches are title-only (#1293), so a list for
    "Entangled" by one author carries other authors' "Entangled" too.
    """
    from shelfmark.core.auto_download import release_names_book, wanted_languages

    languages = wanted_languages(user_id)

    def _matches(release: Release) -> bool:
        # The flag only feeds Get; a matcher failure must not cost the modal its list.
        try:
            return release_names_book(release, book, languages=languages)
        except Exception:  # noqa: BLE001
            logger.warning("Could not match release %s to the book", release.source_id)
            return False

    return [{**serialize_release(release), "book_match": _matches(release)} for release in releases]


@dataclass(frozen=True)
class BookReleaseSearch:
    """Releases found for one book, serialized and marked with ``book_match``.

    ``sources`` are the instances of the title search, which the release route reads
    for column config and search info. ``author_query`` is the title-and-author query
    of the fallback search, or None when it did not run.
    """

    sources: dict[str, ReleaseSource]
    releases: list[dict[str, Any]]
    errors: list[str]
    author_query: str | None = None


def search_releases_for_book(
    source_names: list[str],
    book: BookMetadata,
    *,
    user_id: int | None,
    **search_kwargs: Any,
) -> BookReleaseSearch:
    """Search for a book's releases, then by title and author if none names the book.

    The first search is title-only (#1293). On a common title an indexer can fill its
    page with other books of that name and never return this one: MyAnonamouse returned
    Rebecca Quinn's "Entangled" only for "Entangled Rebecca Quinn". When no release
    passes ``book_match``, each title-only source (``ReleaseSource.title_only_search``)
    whose title search returned releases is asked once more with "<title> <primary
    author>" as a manual query, within what is left of the same search budget, and its
    new releases are added. Other sources already search with the author, a source that
    returned nothing for the title will not find more with the author added, and a
    failed source is not asked again. A search the caller already narrowed
    (``manual_query``, ``source_filters``) gets no fallback.

    The fallback's own errors are logged, not returned: the user asked for the title
    search, and a failed extra search must not turn its honest "no releases" into an
    error.
    """
    started = time.monotonic()
    sources, releases, errors = search_releases_across_sources(
        source_names, book, user_id=user_id, **search_kwargs
    )
    serialized = serialize_releases_for_book(releases, book, user_id=user_id)

    narrowed = bool(search_kwargs.get("manual_query")) or (
        search_kwargs.get("source_filters") is not None
    )
    query = "" if narrowed else author_fallback_query(book)
    returned = {r["source"] for r in serialized}
    answered = [
        name
        for name in source_names
        if name in returned and getattr(sources.get(name), "title_only_search", False)
    ]
    if not query or not answered or any(r["book_match"] for r in serialized):
        return BookReleaseSearch(sources, serialized, errors)

    remaining = search_deadline.budget_seconds() - (time.monotonic() - started)
    if remaining < search_deadline.DEFAULT_UNIT_RESERVE_SECONDS:
        logger.info("No release names %r; no time left to search %r", book.title, query)
        return BookReleaseSearch(sources, serialized, errors)

    logger.info("No release names %r by its author; searching %r", book.title, query)
    _, more, more_errors = search_releases_across_sources(
        answered,
        book,
        budget=remaining,
        user_id=user_id,
        **{**search_kwargs, "manual_query": query},
    )
    seen = {(r["source"], r["source_id"]) for r in serialized}
    added = 0
    for release in serialize_releases_for_book(more, book, user_id=user_id):
        key = (release["source"], release["source_id"])
        if key in seen:
            continue
        seen.add(key)
        serialized.append(release)
        added += 1
    matched = sum(1 for r in serialized if r["book_match"])
    logger.info("Search %r added %d release(s); %d name the book", query, added, matched)
    for error in more_errors:
        logger.warning("Title-and-author search failed: %s", error)
    return BookReleaseSearch(sources, serialized, errors, author_query=query)
