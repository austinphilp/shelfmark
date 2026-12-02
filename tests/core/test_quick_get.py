"""Server-side Get: best-release ranking, download payload, and the search/queue flow.

The ranking cases mirror src/frontend/src/tests/releaseRanking.test.ts so the Python port
of selectBestRelease keeps choosing the same release the web UI's Get button would.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from shelfmark.core import quick_get
from shelfmark.core.quick_get import (
    QuickGetError,
    Requester,
    build_release_download_payload,
    select_best_release,
)
from shelfmark.metadata_providers import BookMetadata
from shelfmark.release_sources import Release

PREFERENCES = [
    {"id": "epub", "enabled": True},
    {"id": "azw3", "enabled": True},
    {"id": "pdf", "enabled": True},
]
REQUESTER = Requester(user_id=1, username="admin")


def _release(**overrides: object) -> dict:
    return {
        "source": "prowlarr",
        "source_id": "release",
        "title": "Book",
        "book_match": True,
        **overrides,
    }


class TestSelectBestReleaseMirrorsFrontend:
    def test_prefers_highest_ranked_enabled_format_before_swarm(self):
        epub = _release(source_id="epub", format="epub", seeders=1, leechers=20)
        azw3 = _release(source_id="azw3", format="azw3", seeders=100, leechers=1)

        assert select_best_release([azw3, epub], PREFERENCES) is epub

    def test_breaks_same_format_ties_by_seed_ratio_then_seeders(self):
        lower = _release(source_id="lower", format="epub", seeders=20, leechers=10)
        higher = _release(source_id="higher", format="epub", seeders=8, leechers=2)
        more_seeds = _release(source_id="more-seeds", format="epub", seeders=16, leechers=4)

        assert select_best_release([lower, higher], PREFERENCES) is higher
        assert select_best_release([higher, more_seeds], PREFERENCES) is more_seeds

    def test_prefers_known_swarm_over_missing_data_and_handles_zero_leechers(self):
        unknown = _release(source_id="unknown", format="epub")
        no_leechers = _release(source_id="no-leechers", format="epub", seeders=1, leechers=0)

        assert select_best_release([unknown, no_leechers], PREFERENCES) is no_leechers

    def test_unconfigured_formats_rank_after_configured_formats(self):
        other = _release(source_id="other", format="lit", seeders=50, leechers=1)
        pdf = _release(source_id="pdf", format="pdf")

        assert select_best_release([other, pdf], PREFERENCES) is pdf

    def test_skips_disabled_configured_formats_but_keeps_unknown_others(self):
        disabled = _release(source_id="disabled", format="azw3")
        other = _release(source_id="other", format="lit")
        configured = [
            {**item, "enabled": False} if item["id"] == "azw3" else item for item in PREFERENCES
        ]

        assert select_best_release([disabled, other], configured) is other
        assert select_best_release([disabled], configured) is None

    def test_uses_deterministic_source_and_source_id_fallback(self):
        later = _release(source="prowlarr", source_id="z", format="epub")
        earlier = _release(source="newznab", source_id="a", format="epub")

        assert select_best_release([later, earlier], PREFERENCES) is earlier


class TestSelectBestReleaseInputs:
    def test_extra_formats_count_toward_the_rank(self):
        # A pack listed as "zip" that contains an epub ranks as an epub (getReleaseFormats).
        pack = _release(source_id="pack", format="zip", extra={"formats": ["EPUB"]})
        pdf = _release(source_id="pdf", format="pdf", seeders=100, leechers=1)

        assert select_best_release([pdf, pack], PREFERENCES) is pack

    def test_skips_releases_not_marked_as_this_book(self):
        # Ranking ignores title and author, so only the book_match gate keeps a
        # well-seeded same-titled book by someone else from winning.
        other_author = _release(source_id="other", format="epub", book_match=False, seeders=99)
        unmarked = {"source": "prowlarr", "source_id": "unmarked", "title": "Book"}
        wanted = _release(source_id="wanted", format="pdf", seeders=1, leechers=5)

        assert select_best_release([other_author, unmarked, wanted], PREFERENCES) is wanted
        assert select_best_release([other_author, unmarked], PREFERENCES) is None

    def test_empty_preferences_accept_every_release(self):
        # /api/config falls back to [] when the setting is missing; Get still picks something.
        seeded = _release(source_id="seeded", format="m4b", seeders=5, leechers=1)

        assert select_best_release([_release(format="mp3"), seeded], []) is seeded


def _book(**overrides: object) -> BookMetadata:
    values: dict = {
        "provider": "hardcover",
        "provider_id": "42",
        "title": "A Fire Upon the Deep",
        "authors": ["Vernor Vinge"],
        "publish_year": 1992,
        "series_name": "Zones of Thought",
        "series_position": 1.0,
        **overrides,
    }
    return BookMetadata(**values)


class TestBuildReleaseDownloadPayload:
    def test_book_fields_come_from_metadata_and_language_from_the_release(self):
        release = _release(
            source_id="abc",
            format="m4b",
            size="1 GB",
            protocol="torrent",
            language="de",
            extra={"downloads": 7},
        )

        payload = build_release_download_payload(_book(language="en"), release, "audiobook")

        assert payload == {
            "source": "prowlarr",
            "source_id": "abc",
            "title": "A Fire Upon the Deep",
            "author": "Vernor Vinge",
            "year": "1992",
            "format": "m4b",
            "size": "1 GB",
            "downloads": 7,
            "protocol": "torrent",
            "extra": {"downloads": 7},
            "content_type": "audiobook",
            "series_name": "Zones of Thought",
            "series_position": 1.0,
            "language": "de",
        }

    def test_missing_authors_and_downloads_use_frontend_fallbacks(self):
        payload = build_release_download_payload(_book(authors=[]), _release(), "ebook")

        assert payload["author"] == "Unknown"
        assert payload["downloads"] == 0


class _FakeSource:
    def __init__(self, releases: list[Release]) -> None:
        self._releases = releases

    def search(self, book, plan, *, expand_search=False, content_type="ebook"):
        return self._releases


@pytest.fixture
def wired_get(monkeypatch):
    """Stub the metadata provider, release sources, settings and queue around quick_get."""
    queued: list[tuple[dict, dict]] = []
    state = SimpleNamespace(
        book=_book(),
        releases=[
            Release(
                source="prowlarr",
                source_id="mp3",
                title="A Fire Upon the Deep - Vernor Vinge (mp3)",
                format="mp3",
            ),
            Release(
                source="prowlarr",
                source_id="m4b",
                title="A Fire Upon the Deep",
                extra={"author": "Vernor Vinge"},
                format="m4b",
                size="900 MB",
                seeders=3,
                leechers=1,
            ),
        ],
        queue_result=(True, None),
        queued=queued,
    )

    provider = SimpleNamespace(get_book=lambda provider_id: state.book)
    monkeypatch.setattr("shelfmark.metadata_providers.is_provider_registered", lambda n: True)
    monkeypatch.setattr("shelfmark.metadata_providers.get_provider", lambda n, **kw: provider)
    monkeypatch.setattr(
        "shelfmark.release_sources.list_available_sources",
        lambda: [{"name": "prowlarr", "enabled": True}, {"name": "irc", "enabled": False}],
    )
    monkeypatch.setattr(
        "shelfmark.release_sources.get_source", lambda name: _FakeSource(state.releases)
    )
    monkeypatch.setattr(
        quick_get.app_config,
        "get",
        lambda key, default=None, user_id=None: (
            [{"id": "m4b", "enabled": True}, {"id": "mp3", "enabled": True}]
            if key == "BEST_RELEASE_FORMATS_AUDIOBOOK"
            else default
        ),
    )

    def _queue(payload, priority, *, user_id=None, username=None):
        queued.append((payload, {"user_id": user_id, "username": username}))
        return state.queue_result

    monkeypatch.setattr("shelfmark.download.orchestrator.queue_release", _queue)
    return state


class TestQuickGet:
    def test_queues_the_best_release_as_the_requester(self, wired_get):
        result = quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)

        assert result.release_title == "A Fire Upon the Deep"
        assert result.format == "m4b"
        payload, identity = wired_get.queued[0]
        assert payload["source_id"] == "m4b"
        assert payload["content_type"] == "audiobook"
        assert identity == {"user_id": 1, "username": "admin"}

    def test_reports_source_errors_when_nothing_is_eligible(self, wired_get, monkeypatch):
        monkeypatch.setattr(
            "shelfmark.release_sources.get_source",
            lambda name: (_ for _ in ()).throw(ValueError(name)),
        )

        with pytest.raises(QuickGetError, match="Unknown source: prowlarr"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)
        assert wired_get.queued == []

    def test_reports_no_releases(self, wired_get):
        wired_get.releases = []

        with pytest.raises(QuickGetError, match="No eligible audiobook releases found"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)

    def test_never_queues_a_same_titled_book_by_another_author(self, wired_get):
        # The Entangled incident: Hardcover's "Entangled" by Rebecca Quinn, while the
        # title-only search returned Graham Hancock's "Entangled", better seeded and the
        # only release in a preferred format.
        wired_get.book = _book(title="Entangled", authors=["Rebecca Quinn"], series_name=None)
        hancock = Release(
            source="prowlarr",
            source_id="hancock",
            title="Entangled",
            format="m4b",
            seeders=19,
            leechers=0,
            extra={"author": "Graham Hancock"},
        )
        radin = Release(
            source="prowlarr",
            source_id="radin",
            title="Entangled Minds: Extrasensory Experiences in a Quantum Reality",
            format="m4b",
            seeders=25,
            leechers=0,
            extra={"author": "Dean Radin"},
        )
        quinn = Release(
            source="prowlarr",
            source_id="quinn",
            title="Entangled",
            format="mp3",
            seeders=2,
            leechers=4,
            extra={"author": "Rebecca Quinn"},
        )
        wired_get.releases = [hancock, radin, quinn]

        assert quick_get.quick_get("hardcover:42", "audiobook", REQUESTER).format == "mp3"
        assert wired_get.queued[0][0]["source_id"] == "quinn"

        wired_get.releases = [hancock, radin]
        with pytest.raises(QuickGetError, match="No audiobook release matches 'Entangled'"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)
        assert len(wired_get.queued) == 1

    def test_a_co_written_book_may_be_listed_under_any_author(self, wired_get):
        wired_get.book = _book(
            title="Good Omens", authors=["Neil Gaiman", "Terry Pratchett"], series_name=None
        )
        wired_get.releases = [
            Release(
                source="prowlarr",
                source_id="omens",
                title="Good Omens",
                format="m4b",
                extra={"author": "Terry Pratchett"},
            )
        ]

        assert quick_get.quick_get("hardcover:42", "audiobook", REQUESTER).format == "m4b"

    def test_finds_by_title_and_author_what_the_title_search_missed(self, wired_get, monkeypatch):
        # MAM returned Rebecca Quinn's "Entangled" only for "Entangled Rebecca Quinn".
        wired_get.book = _book(title="Entangled", authors=["Rebecca Quinn"], series_name=None)
        hancock = Release(
            source="prowlarr",
            source_id="hancock",
            title="Entangled",
            format="m4b",
            extra={"author": "Graham Hancock"},
        )
        quinn = Release(
            source="prowlarr",
            source_id="quinn",
            title="Entangled",
            format="mp3",
            extra={"author": "Rebecca Quinn"},
        )

        class _ByQuery:
            title_only_search = True

            def search(self, book, plan, *, expand_search=False, content_type="ebook"):
                return (
                    [hancock, quinn]
                    if plan.manual_query == "Entangled Rebecca Quinn"
                    else [hancock]
                )

        monkeypatch.setattr("shelfmark.release_sources.get_source", lambda name: _ByQuery())

        assert quick_get.quick_get("hardcover:42", "audiobook", REQUESTER).format == "mp3"
        assert wired_get.queued[0][0]["source_id"] == "quinn"

    def test_an_unreadable_co_author_does_not_let_any_author_match(self, wired_get):
        # A name with no usable surname is skipped rather than treated as "no author".
        wired_get.book = _book(
            title="Good Omens", authors=["Terry Pratchett", "村上春樹"], series_name=None
        )
        wired_get.releases = [
            Release(
                source="prowlarr",
                source_id="smith",
                title="Good Omens",
                format="m4b",
                extra={"author": "John Smith"},
            )
        ]

        with pytest.raises(QuickGetError, match="No audiobook release matches"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)

    def test_the_no_match_message_keeps_the_first_source_error(self, wired_get, monkeypatch):
        wired_get.book = _book(title="Entangled", authors=["Rebecca Quinn"], series_name=None)
        hancock = Release(
            source="prowlarr",
            source_id="hancock",
            title="Entangled",
            format="m4b",
            extra={"author": "Graham Hancock"},
        )
        monkeypatch.setattr(
            "shelfmark.core.release_search.search_releases_across_sources",
            lambda *a, **kw: ({}, [hancock], ["irc: offline"]),
        )

        with pytest.raises(QuickGetError, match=r"No audiobook release matches .*\(irc: offline\)"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)

    def test_a_matcher_error_marks_the_release_unmatched_without_failing(self, monkeypatch):
        from shelfmark.core.release_search import serialize_releases_for_book

        def _boom(*args, **kwargs):
            raise ValueError("bad title")

        monkeypatch.setattr("shelfmark.core.auto_download.release_names_book", _boom)
        release = Release(source="prowlarr", source_id="r1", title="Entangled", format="m4b")

        serialized = serialize_releases_for_book([release], _book(), user_id=1)

        assert [(r["source_id"], r["book_match"]) for r in serialized] == [("r1", False)]

    def test_surfaces_queue_failures(self, wired_get):
        wired_get.queue_result = (False, "Already in queue")

        with pytest.raises(QuickGetError, match="Already in queue"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)

    @pytest.mark.parametrize("book_id", ["42", ":42", "hardcover:"])
    def test_rejects_malformed_ids(self, wired_get, book_id):
        with pytest.raises(QuickGetError, match="Invalid book id"):
            quick_get.quick_get(book_id, "audiobook", REQUESTER)

    def test_rejects_unknown_books(self, wired_get):
        wired_get.book = None

        with pytest.raises(QuickGetError, match="Book not found"):
            quick_get.quick_get("hardcover:42", "audiobook", REQUESTER)


class TestSearchBooks:
    def test_returns_ids_quick_get_accepts(self, monkeypatch):
        seen: dict = {}

        def _search(options):
            seen["options"] = options
            return SimpleNamespace(books=[_book(), _book(provider_id="43", authors=[])])

        provider = SimpleNamespace(
            is_available=lambda: True, display_name="Hardcover", search_paginated=_search
        )

        def _configured(content_type="ebook", user_id=None):
            seen["args"] = (content_type, user_id)
            return provider

        monkeypatch.setattr("shelfmark.metadata_providers.get_configured_provider", _configured)

        books = quick_get.search_books("fire upon", "audiobook", REQUESTER, limit=5)

        assert [(b.id, b.author, b.year) for b in books] == [
            ("hardcover:42", "Vernor Vinge", 1992),
            ("hardcover:43", "Unknown", 1992),
        ]
        assert seen["args"] == ("audiobook", 1)
        assert (seen["options"].query, seen["options"].limit) == ("fire upon", 5)

    def test_unavailable_provider_is_an_error(self, monkeypatch):
        provider = SimpleNamespace(is_available=lambda: False, display_name="Hardcover")
        monkeypatch.setattr(
            "shelfmark.metadata_providers.get_configured_provider", lambda **kw: provider
        )

        with pytest.raises(QuickGetError, match="Hardcover is not available"):
            quick_get.search_books("x", "ebook", REQUESTER)


def test_tie_break_ignores_case_like_locale_compare():
    # localeCompare puts "a" before "B"; plain code-point order would not.
    upper = _release(source_id="B", format="epub")
    lower = _release(source_id="a", format="epub")

    assert select_best_release([upper, lower], PREFERENCES) is lower
