"""The /mcp endpoint: bearer-token auth, JSON-RPC handling, and the two tools."""

from __future__ import annotations

import importlib
import os
import tempfile
from unittest.mock import patch

import pytest

from shelfmark.api import mcp
from shelfmark.config import env
from shelfmark.core.quick_get import BookSummary, QueuedDownload, QuickGetError

TOKEN = "mcp-test-token"


@pytest.fixture(scope="module")
def main_module():
    with patch("shelfmark.download.orchestrator.start"):
        import shelfmark.main as main

        importlib.reload(main)
        return main


@pytest.fixture
def user_db():
    from shelfmark.core.user_db import UserDB

    with tempfile.TemporaryDirectory() as tmpdir:
        db = UserDB(os.path.join(tmpdir, "users.db"))
        db.initialize()
        yield db


@pytest.fixture
def client(main_module, user_db, monkeypatch):
    monkeypatch.setattr(env, "SHELFMARK_MCP_TOKEN", TOKEN)
    monkeypatch.setattr(main_module, "user_db", user_db)
    return main_module.app.test_client()


def _rpc(client, method, params=None, *, token=TOKEN, message_id=1):
    body = {"jsonrpc": "2.0", "id": message_id, "method": method}
    if params is not None:
        body["params"] = params
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/mcp", json=body, headers=headers)


def _call(client, name, arguments):
    response = _rpc(client, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200
    return response.get_json()["result"]


class TestAuth:
    @pytest.mark.parametrize("token", [None, "wrong-token"])
    def test_requests_without_the_token_get_401_and_run_nothing(self, client, token):
        with patch.object(mcp, "search_books") as search:
            response = _rpc(
                client, "tools/call", {"name": "search", "arguments": {"query": "x"}}, token=token
            )

        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"].startswith("Bearer")
        search.assert_not_called()

    def test_non_bearer_scheme_is_rejected(self, client):
        response = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": f"Basic {TOKEN}"},
        )

        assert response.status_code == 401

    def test_endpoint_is_off_without_a_configured_token(self, client, monkeypatch):
        # An empty configured token must never match an empty presented one.
        monkeypatch.setattr(env, "SHELFMARK_MCP_TOKEN", "")

        assert _rpc(client, "ping", token="").status_code == 404
        assert _rpc(client, "ping").status_code == 404

    def test_get_with_token_is_405_since_no_sse_stream_is_offered(self, client):
        response = client.get("/mcp", headers={"Authorization": f"Bearer {TOKEN}"})

        assert response.status_code == 405
        assert response.headers["Allow"] == "POST"


class TestProtocol:
    def test_initialize_echoes_a_supported_version_and_offers_tools(self, client):
        result = _rpc(client, "initialize", {"protocolVersion": "2025-03-26"}).get_json()["result"]

        assert result["protocolVersion"] == "2025-03-26"
        assert result["capabilities"] == {"tools": {"listChanged": False}}
        assert result["serverInfo"]["name"] == "shelfmark"

    def test_initialize_falls_back_for_unknown_versions(self, client):
        result = _rpc(client, "initialize", {"protocolVersion": "1999-01-01"}).get_json()["result"]

        assert result["protocolVersion"] == mcp.FALLBACK_PROTOCOL_VERSION

    def test_notifications_are_accepted_without_a_body(self, client):
        response = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )

        assert response.status_code == 202
        assert response.data == b""

    def test_exposes_exactly_search_and_quick_get(self, client):
        tools = _rpc(client, "tools/list").get_json()["result"]["tools"]

        assert [tool["name"] for tool in tools] == ["search", "quick_get"]

    def test_unknown_methods_and_tools_are_json_rpc_errors(self, client):
        assert _rpc(client, "resources/list").get_json()["error"]["code"] == -32601
        response = _rpc(client, "tools/call", {"name": "pick_release", "arguments": {}})
        assert response.get_json()["error"]["code"] == -32602

    def test_invalid_json_is_a_parse_error(self, client):
        response = client.post(
            "/mcp",
            data="{",
            headers={"Authorization": f"Bearer {TOKEN}"},
            content_type="application/json",
        )

        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == -32700


class TestTools:
    def test_search_defaults_to_audiobook_and_runs_as_the_first_admin(self, client, user_db):
        admin = user_db.create_user(username="root", role="admin")
        books = [
            BookSummary(
                id="hardcover:42", title="A Fire Upon the Deep", author="Vernor Vinge", year=1992
            )
        ]

        with patch.object(mcp, "search_books", return_value=books) as search:
            result = _call(client, "search", {"query": "A Fire Upon the Deep"})

        query, content_type, requester = search.call_args.args
        assert (query, content_type) == ("A Fire Upon the Deep", "audiobook")
        assert (requester.user_id, requester.username) == (admin["id"], "root")
        assert result["isError"] is False
        assert result["structuredContent"]["books"] == [
            {
                "id": "hardcover:42",
                "title": "A Fire Upon the Deep",
                "author": "Vernor Vinge",
                "year": 1992,
            }
        ]

    def test_quick_get_reports_the_queued_release(self, client):
        queued = QueuedDownload(
            book_title="Dune", release_title="Dune.epub", format="epub", size="1 MB"
        )

        with patch.object(mcp, "quick_get", return_value=queued) as get:
            result = _call(client, "quick_get", {"id": "hardcover:1", "content_type": "ebook"})

        assert get.call_args.args[:2] == ("hardcover:1", "ebook")
        assert result["isError"] is False
        assert result["structuredContent"]["status"] == "queued"
        assert result["structuredContent"]["release_title"] == "Dune.epub"

    def test_quick_get_failures_are_tool_errors(self, client):
        with patch.object(
            mcp, "quick_get", side_effect=QuickGetError("No eligible ebook releases found")
        ):
            result = _call(client, "quick_get", {"id": "hardcover:1", "content_type": "ebook"})

        assert result["isError"] is True
        assert result["structuredContent"] == {"error": "No eligible ebook releases found"}

    @pytest.mark.parametrize(
        ("name", "arguments", "message"),
        [
            ("search", {"query": "x", "content_type": "comic"}, "content_type must be"),
            ("search", {"query": "  "}, "query must be a non-empty string"),
            ("quick_get", {}, "id must be a non-empty string"),
            ("quick_get", {"id": "a:1", "indexer": "mam"}, "Unexpected arguments: indexer"),
        ],
    )
    def test_invalid_arguments_are_tool_errors(self, client, name, arguments, message):
        with patch.object(mcp, "search_books") as search, patch.object(mcp, "quick_get") as get:
            result = _call(client, name, arguments)

        assert result["isError"] is True
        assert message in result["structuredContent"]["error"]
        search.assert_not_called()
        get.assert_not_called()

    def test_unexpected_failures_do_not_leak_details(self, client):
        with patch.object(mcp, "search_books", side_effect=RuntimeError("secret upstream detail")):
            result = _call(client, "search", {"query": "x"})

        assert result["isError"] is True
        assert "secret" not in result["content"][0]["text"]


class TestHardening:
    def test_proxy_auth_mode_does_not_block_the_bearer_token(self, client, main_module):
        # /mcp has its own token, so the proxy middleware must not demand proxy headers.
        with patch.object(main_module, "get_auth_mode", return_value="proxy"):
            response = _rpc(client, "ping")

        assert response.status_code == 200
        assert response.get_json()["result"] == {}

    @pytest.mark.parametrize("name", [["search"], {"a": 1}, None])
    def test_non_string_tool_names_are_json_rpc_errors(self, client, name):
        response = _rpc(client, "tools/call", {"name": name, "arguments": {}})

        assert response.status_code == 200
        assert response.get_json()["error"]["code"] == -32602

    def test_any_tool_exception_becomes_a_tool_error(self, client):
        with patch.object(mcp, "search_books", side_effect=KeyError("boom")):
            result = _call(client, "search", {"query": "x"})

        assert result["isError"] is True

    def test_null_ids_are_invalid_requests(self, client):
        assert _rpc(client, "ping", message_id=None).get_json()["error"]["code"] == -32600

    def test_unsupported_protocol_version_header_is_400(self, client):
        response = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": f"Bearer {TOKEN}", "MCP-Protocol-Version": "1999-01-01"},
        )

        assert response.status_code == 400
