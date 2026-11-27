"""Model Context Protocol endpoint exposing book search and one-click Get.

A minimal, stateless implementation of the MCP Streamable HTTP transport: every
JSON-RPC request is a POST answered with a single ``application/json`` response. No
server-initiated stream is offered, so GET and DELETE answer 405 as the transport
allows. The official Python SDK is ASGI-only, while Shelfmark runs Flask under gevent.

Every request needs ``Authorization: Bearer <SHELFMARK_MCP_TOKEN>``. When the variable
is unset the endpoint is off and answers 404.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from flask import Flask, Response, jsonify, request

from shelfmark.config import env
from shelfmark.core.logger import setup_logger
from shelfmark.core.quick_get import (
    ContentType,
    QuickGetError,
    Requester,
    quick_get,
    search_books,
)

if TYPE_CHECKING:
    from collections.abc import Callable

logger = setup_logger(__name__)

MCP_PATH = "/mcp"
FALLBACK_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"})
SEARCH_RESULT_LIMIT = 10
_MAX_QUERY_LENGTH = 300
_CONTENT_TYPES: tuple[ContentType, ...] = ("ebook", "audiobook")

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602

_CONTENT_TYPE_SCHEMA = {
    "type": "string",
    "enum": list(_CONTENT_TYPES),
    "default": "audiobook",
    "description": "Search audiobooks or ebooks.",
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "search",
        "title": "Search books",
        "description": (
            "Search Shelfmark's metadata provider for books. Returns up to "
            f"{SEARCH_RESULT_LIMIT} matches with title, author, year and the id quick_get needs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Title, author, or both."},
                "content_type": _CONTENT_TYPE_SCHEMA,
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "quick_get",
        "title": "Download a book",
        "description": (
            "Queue a download of a book found with search. Shelfmark searches its release "
            "sources and picks the best release itself, like the Get button in the web UI."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "A book id returned by search."},
                "content_type": _CONTENT_TYPE_SCHEMA,
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
]


class _ToolInputError(Exception):
    """Arguments that do not match the tool's input schema."""


def _is_authorized(authorization: str | None) -> bool:
    scheme, _, token = (authorization or "").strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return False
    return hmac.compare_digest(token.encode("utf-8"), env.SHELFMARK_MCP_TOKEN.encode("utf-8"))


def _result(message_id: object, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def _content_type_arg(arguments: dict[str, Any]) -> ContentType:
    value = arguments.get("content_type", "audiobook")
    for content_type in _CONTENT_TYPES:
        if value == content_type:
            return content_type
    msg = "content_type must be 'ebook' or 'audiobook'"
    raise _ToolInputError(msg)


def _string_arg(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        msg = f"{name} must be a non-empty string"
        raise _ToolInputError(msg)
    if len(value) > _MAX_QUERY_LENGTH:
        msg = f"{name} must be at most {_MAX_QUERY_LENGTH} characters"
        raise _ToolInputError(msg)
    return value.strip()


def _run_tool(name: str, arguments: dict[str, Any], requester: Requester) -> dict[str, Any]:
    allowed = {"search": {"query", "content_type"}, "quick_get": {"id", "content_type"}}[name]
    unexpected = sorted(set(arguments) - allowed)
    if unexpected:
        msg = f"Unexpected arguments: {', '.join(unexpected)}"
        raise _ToolInputError(msg)

    content_type = _content_type_arg(arguments)
    if name == "search":
        query = _string_arg(arguments, "query")
        books = search_books(query, content_type, requester, limit=SEARCH_RESULT_LIMIT)
        return {"content_type": content_type, "books": [asdict(book) for book in books]}

    queued = quick_get(_string_arg(arguments, "id"), content_type, requester)
    return {"status": "queued", "content_type": content_type, **asdict(queued)}


def _call_tool(params: dict[str, Any], get_requester: Callable[[], Requester]) -> dict[str, Any]:
    name = params["name"]
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _tool_result({"error": "arguments must be an object"}, is_error=True)
    try:
        return _tool_result(_run_tool(name, arguments, get_requester()))
    except (_ToolInputError, QuickGetError) as exc:
        return _tool_result({"error": str(exc)}, is_error=True)
    except Exception:  # A tool failure must reach the client as a tool error, not a 500.
        logger.exception("MCP tool %s failed", name)
        return _tool_result({"error": f"{name} failed; see the Shelfmark log"}, is_error=True)


def _initialize(params: dict[str, Any]) -> dict[str, Any]:
    requested = params.get("protocolVersion")
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else FALLBACK_PROTOCOL_VERSION
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "shelfmark", "version": env.BUILD_VERSION},
    }


def handle_message(
    message: object, get_requester: Callable[[], Requester]
) -> dict[str, Any] | None:
    """Answer one JSON-RPC message. Returns None for notifications and responses."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, _INVALID_REQUEST, "Expected a JSON-RPC 2.0 message object")
    method = message.get("method")
    if "id" not in message or not isinstance(method, str):
        # Notifications (e.g. notifications/initialized) and client responses need no reply.
        return None

    message_id = message["id"]
    if not isinstance(message_id, str | int) or isinstance(message_id, bool):
        return _error(None, _INVALID_REQUEST, "id must be a string or number")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(message_id, _INVALID_PARAMS, "params must be an object")

    if method == "initialize":
        return _result(message_id, _initialize(params))
    if method == "ping":
        return _result(message_id, {})
    if method == "tools/list":
        return _result(message_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in {tool["name"] for tool in TOOLS}:
            return _error(message_id, _INVALID_PARAMS, f"Unknown tool: {params.get('name')}")
        return _result(message_id, _call_tool(params, get_requester))
    return _error(message_id, _METHOD_NOT_FOUND, f"Method not found: {method}")


def register_mcp_routes(app: Flask, get_requester: Callable[[], Requester]) -> None:
    """Serve the MCP endpoint at ``/mcp``, running tools as ``get_requester()``."""

    def mcp_endpoint() -> Response | tuple[Response, int]:
        if not env.SHELFMARK_MCP_TOKEN:
            return jsonify({"error": "MCP endpoint is disabled"}), 404
        if not _is_authorized(request.headers.get("Authorization")):
            response = jsonify({"error": "Unauthorized"})
            response.headers["WWW-Authenticate"] = 'Bearer realm="shelfmark-mcp"'
            return response, 401
        protocol_version = request.headers.get("MCP-Protocol-Version")
        if protocol_version and protocol_version not in SUPPORTED_PROTOCOL_VERSIONS:
            return jsonify({"error": f"Unsupported MCP-Protocol-Version: {protocol_version}"}), 400
        if request.method != "POST":
            response = jsonify({"error": "This MCP server does not offer an SSE stream"})
            response.headers["Allow"] = "POST"
            return response, 405

        try:
            message = json.loads(request.get_data(as_text=True))
        except ValueError, RecursionError:
            return jsonify(_error(None, _PARSE_ERROR, "Request body is not valid JSON")), 400

        reply = handle_message(message, get_requester)
        if reply is None:
            return Response(status=202)
        return jsonify(reply)

    app.add_url_rule(MCP_PATH, "mcp_endpoint", mcp_endpoint, methods=["GET", "POST", "DELETE"])
