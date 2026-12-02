"""Tests for the per-source release search helper extracted from ``/api/releases``."""

from __future__ import annotations

from typing import Any

import pytest

from shelfmark.core import release_search
from shelfmark.metadata_providers import BookMetadata
from shelfmark.release_sources import SourceUnavailableError


def _book(**overrides: Any) -> BookMetadata:
    fields: dict[str, Any] = {
        "provider": "manual",
        "provider_id": "1",
        "title": "Dungeon Crawler Carl",
        "authors": ["Matt Dinniman"],
        "isbn_13": "9780593820247",
    }
    fields.update(overrides)
    return BookMetadata(**fields)


class _Source:
    def __init__(self, result: list[str] | None = None, error: Exception | None = None) -> None:
        self.result = result if result is not None else []
        self.error = error
        self.calls: list[tuple[Any, Any, bool, str]] = []

    def search(
        self, book: BookMetadata, plan: Any, *, expand_search: bool, content_type: str
    ) -> list[str]:
        self.calls.append((book, plan, expand_search, content_type))
        if self.error is not None:
            raise self.error
        return list(self.result)


def test_unknown_source_returns_error_tuple(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(name: str) -> Any:
        msg = f"Unknown source: {name}"
        raise ValueError(msg)

    monkeypatch.setattr("shelfmark.release_sources.get_source", _raise)

    source, releases, error = release_search.search_source_releases("nope", _book())

    assert source is None
    assert releases == []
    assert error == "Unknown source: nope"


@pytest.mark.parametrize(
    "exc",
    [SourceUnavailableError("down"), OSError("boom"), RuntimeError("bad"), ValueError("odd")],
    ids=["unavailable", "oserror", "runtime", "valueerror"],
)
def test_source_failures_become_messages(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    src = _Source(error=exc)
    monkeypatch.setattr("shelfmark.release_sources.get_source", lambda _name: src)

    source, releases, error = release_search.search_source_releases("s", _book())

    assert source is None
    assert releases == []
    assert error == f"s: {exc!s}"


def test_error_detail_can_be_withheld(monkeypatch: pytest.MonkeyPatch) -> None:
    src = _Source(error=OSError("connect to http://10.0.0.5:9117 refused"))
    monkeypatch.setattr("shelfmark.release_sources.get_source", lambda _name: src)

    _source, _releases, error = release_search.search_source_releases(
        "s", _book(), include_error_detail=False
    )

    assert error == "s: search failed"


def test_unavailable_message_is_kept_when_detail_is_withheld(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = _Source(error=SourceUnavailableError("Anna's Archive is not reachable"))
    monkeypatch.setattr("shelfmark.release_sources.get_source", lambda _name: src)

    _source, _releases, error = release_search.search_source_releases(
        "s", _book(), include_error_detail=False
    )

    assert error == "s: Anna's Archive is not reachable"


def test_success_returns_source_and_forwards_search_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = _Source(result=["r1", "r2"])
    monkeypatch.setattr("shelfmark.release_sources.get_source", lambda _name: src)

    source, releases, error = release_search.search_source_releases(
        "s", _book(), expand_search=True, content_type="audiobook"
    )

    assert source is src
    assert releases == ["r1", "r2"]
    assert error is None
    book, plan, expand_search, content_type = src.calls[0]
    assert book.title == "Dungeon Crawler Carl"
    assert "dungeon crawler carl" in plan.primary_query.lower()
    assert plan.isbn_candidates == ["9780593820247"]
    assert expand_search is True
    assert content_type == "audiobook"


def test_plan_receives_filters_and_user_id(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    real_build = release_search.build_release_search_plan

    def _build(book: BookMetadata, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return real_build(book, **kwargs)

    monkeypatch.setattr(release_search, "build_release_search_plan", _build)
    src = _Source()
    monkeypatch.setattr("shelfmark.release_sources.get_source", lambda _name: src)

    release_search.search_source_releases(
        "s",
        _book(),
        languages=["en"],
        manual_query="dcc",
        indexers=["idx"],
        user_id=42,
    )

    assert captured == {
        "languages": ["en"],
        "manual_query": "dcc",
        "indexers": ["idx"],
        "source_filters": None,
        "user_id": 42,
    }


# --- Title-and-author fallback (search_releases_for_book) ---


def _quinn_book() -> BookMetadata:
    return BookMetadata(
        provider="hardcover", provider_id="1124882", title="Entangled", authors=["Rebecca Quinn"]
    )


def _by(author: str, source_id: str) -> Any:
    from shelfmark.release_sources import Release

    return Release(
        source="prowlarr",
        source_id=source_id,
        title="Entangled",
        format="m4b",
        extra={"author": author},
    )


class _QuerySource:
    """Answers the title search and the title-and-author search from separate lists."""

    title_only_search = True

    def __init__(self, title_hits: list[Any], author_hits: list[Any]) -> None:
        self.title_hits = title_hits
        self.author_hits = author_hits
        self.queries: list[str | None] = []

    def search(self, book: BookMetadata, plan: Any, **_kwargs: Any) -> list[Any]:
        self.queries.append(plan.manual_query)
        return list(self.author_hits if plan.manual_query else self.title_hits)


def _search_with(monkeypatch: pytest.MonkeyPatch, src: Any, **kwargs: Any) -> Any:
    monkeypatch.setattr("shelfmark.release_sources.get_source", lambda _name: src)
    return release_search.search_releases_for_book(
        ["prowlarr"], _quinn_book(), user_id=None, **kwargs
    )


def _matches(found: Any) -> dict[str, bool]:
    return {r["source_id"]: r["book_match"] for r in found.releases}


def test_a_title_search_that_finds_the_book_is_not_repeated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = _QuerySource([_by("Rebecca Quinn", "quinn")], [_by("Rebecca Quinn", "other")])

    found = _search_with(monkeypatch, src)

    assert src.queries == [None]
    assert found.author_query is None
    assert _matches(found) == {"quinn": True}


def test_no_match_by_title_searches_title_and_author_and_merges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Entangled case: the title search returns only Graham Hancock's book; MAM
    # returns Rebecca Quinn's for "Entangled Rebecca Quinn", along with Hancock's again.
    src = _QuerySource(
        [_by("Graham Hancock", "hancock")],
        [_by("Graham Hancock", "hancock"), _by("Rebecca Quinn", "quinn")],
    )

    found = _search_with(monkeypatch, src)

    assert src.queries == [None, "Entangled Rebecca Quinn"]
    assert found.author_query == "Entangled Rebecca Quinn"
    assert _matches(found) == {"hancock": False, "quinn": True}
    assert list(found.sources) == ["prowlarr"]


def test_neither_search_naming_the_book_still_matches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = _QuerySource([_by("Graham Hancock", "hancock")], [_by("Dean Radin", "radin")])

    found = _search_with(monkeypatch, src)

    assert src.queries == [None, "Entangled Rebecca Quinn"]
    assert _matches(found) == {"hancock": False, "radin": False}


def test_a_source_whose_title_search_failed_is_not_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = _Source(error=OSError("down"))

    found = _search_with(monkeypatch, src)

    assert len(src.calls) == 1
    assert found.author_query is None
    assert found.errors == ["prowlarr: down"]


def test_a_search_the_caller_narrowed_gets_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    src = _QuerySource([_by("Graham Hancock", "hancock")], [_by("Rebecca Quinn", "quinn")])

    found = _search_with(monkeypatch, src, manual_query="Entangled")

    assert src.queries == ["Entangled"]
    assert found.author_query is None


def test_the_fallback_only_spends_what_the_title_search_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = _QuerySource([_by("Graham Hancock", "hancock")], [_by("Rebecca Quinn", "quinn")])
    monkeypatch.setattr(release_search.search_deadline, "budget_seconds", lambda: 100.0)
    budgets: list[float | None] = []
    real = release_search.search_releases_across_sources

    def _spy(*args: Any, budget: float | None = None, **kwargs: Any) -> Any:
        budgets.append(budget)
        return real(*args, budget=budget, **kwargs)

    monkeypatch.setattr(release_search, "search_releases_across_sources", _spy)

    _search_with(monkeypatch, src)
    assert budgets[0] is None
    assert budgets[1] is not None
    assert 90.0 < budgets[1] <= 100.0

    budgets.clear()
    src.queries.clear()
    monkeypatch.setattr(release_search.search_deadline, "budget_seconds", lambda: 10.0)
    found = _search_with(monkeypatch, src)
    assert src.queries == [None]
    assert found.author_query is None


def test_a_source_that_already_searches_with_the_author_is_not_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Anna's Archive, IRC, Soulseek and the like put the author in their first query; a
    # second one would only cost a rate-limited request.
    src = _QuerySource([_by("Graham Hancock", "hancock")], [_by("Rebecca Quinn", "quinn")])
    src.title_only_search = False

    found = _search_with(monkeypatch, src)

    assert src.queries == [None]
    assert found.author_query is None


def test_a_title_search_that_found_nothing_is_not_repeated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An indexer that ANDs its terms will not find more once the author is added.
    src = _QuerySource([], [_by("Rebecca Quinn", "quinn")])

    found = _search_with(monkeypatch, src)

    assert src.queries == [None]
    assert found.releases == []


def test_a_failed_fallback_is_not_reported_as_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # The route answers 503 when it has errors and no releases; the user asked for the
    # title search, which worked.
    src = _QuerySource([_by("Graham Hancock", "hancock")], [])

    def _search(book: BookMetadata, plan: Any, **kwargs: Any) -> list[Any]:
        if plan.manual_query:
            raise SourceUnavailableError("could not reach Prowlarr")
        return _QuerySource.search(src, book, plan, **kwargs)

    src.search = _search  # type: ignore[method-assign]

    found = _search_with(monkeypatch, src)

    assert found.author_query == "Entangled Rebecca Quinn"
    assert found.errors == []
    assert _matches(found) == {"hancock": False}
