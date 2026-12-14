"""MCP on the service's own listener: POST /mcp, JSON-RPC 2.0, one plain JSON reply per request.

Protocol revision 2025-06-18, streamable HTTP without the stream: no session, no server-sent events, no
batches. The token and Origin rules are the service's (the `guard` middleware in `rest`); the tools run the
same functions the REST routes run.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ValidationError

from memory_engine import __version__

PROTOCOL_VERSION = "2025-06-18"

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602

INSTRUCTIONS = (
    "Local memory of a project: documents, code graph and decisions. Ask memory_search before reading "
    "files to find where something is described; pass the absolute path of the checkout you work in. "
    "The answer names what was searched and says so when a part was not available. memory_remember keeps "
    "a short note for later sessions; an answer lists matching notes apart from the documents. Never put "
    "credentials (a password, a token, a key) in a note."
)

SEARCH: dict[str, Any] = {
    "name": "memory_search",
    "description": (
        "Answers a question about a project with the fragments of its documents, code graph and decisions "
        "that match, each with file path and lines. The index is brought up to date with the checkout "
        "before answering. The header of the answer shows the checkout, HEAD and the search legs used; "
        "notes say when a part did not run. A line before the fragments grades the match: 'nothing found' "
        "(no quotes, the documents most likely do not answer this), 'weak match' (guesses), 'matched by "
        "meaning' (a normal answer found without the question's words: check the passage); no such line "
        "means a sure match. `detail` chooses the layout: `short` (default) quotes the first two fragments "
        "at length and gives the others as path:lines, `full` quotes every fragment briefly and costs about "
        "half as many tokens again: ask for it only when two quotes were not enough."
    ),
    "schema": {
        "type": "object",
        "properties": {
            "checkout": {
                "type": "string",
                "description": "Absolute path of the project folder (its root, where memory.toml or .memory/ is).",
            },
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": 2000,
                "description": "The question, in plain words or with exact identifiers.",
            },
            "preset": {
                "type": "string",
                "enum": ["fast", "default", "deep"],
                "default": "default",
                "description": "fast: word legs only, no reranker; default: all legs; deep: more candidates.",
            },
            "history": {"type": "boolean", "default": False, "description": "Include files marked as history."},
            "in": {"type": "string", "description": "Only paths starting with this prefix."},
            "budget": {
                "type": "integer",
                "minimum": 300,
                "maximum": 1500,
                "description": "Token budget of the answer.",
            },
            "rerank": {
                "type": "boolean",
                "description": "false skips the reranker: the legs' own order, about ten times faster.",
            },
            "detail": {
                "type": "string",
                "enum": ["short", "full"],
                "default": "short",
                "description": (
                    "short: two long quotes, the rest as addresses. full: a short quote for each, about half "
                    "as many tokens again; only when two quotes were not enough."
                ),
            },
        },
        "required": ["checkout", "query"],
    },
}

STATUS: dict[str, Any] = {
    "name": "memory_status",
    "description": (
        "State of the memory service as JSON: search legs available, models, database, projects and, "
        "for a checkout, what is indexed (files, vectors, graph, decisions)."
    ),
    "schema": {
        "type": "object",
        "properties": {
            "checkout": {"type": "string", "description": "Absolute path of the project folder; optional."},
        },
    },
}

REMEMBER: dict[str, Any] = {
    "name": "memory_remember",
    "description": (
        "Keeps a short note (at most 1024 bytes) for later sessions on this project: what was found out, "
        "decided or left unfinished. Stored with the checkout's branch and commit; shown by memory_search "
        "apart from the project's documents when it matches the question. Not for transcripts, and never "
        "a password, key or token: a note that seems to hold a secret is refused. Never put credentials in "
        "a note; the scan is a safety net, not a guarantee. Expires unless pinned."
    ),
    "schema": {
        "type": "object",
        "properties": {
            "checkout": {
                "type": "string",
                "description": "Absolute path of the project folder (its root, where memory.toml or .memory/ is).",
            },
            "text": {"type": "string", "minLength": 1, "description": "The note, in plain words."},
            "task": {"type": "string", "description": "The task or ticket the note belongs to; optional."},
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Files the note is about, relative to the checkout; the answer says when "
                "one of them changed after the note was written.",
            },
            "pin": {"type": "boolean", "default": False, "description": "true: the note never expires."},
        },
        "required": ["checkout", "text"],
    },
}

STATS: dict[str, Any] = {
    "name": "memory_stats",
    "description": (
        "Usage counts of the memory engine: queries, tokens returned, answer time, match grades. "
        "`scope`: this session (default), the project of `checkout`, or all projects. Facts only."
    ),
    "schema": {
        "type": "object",
        "properties": {
            "checkout": {"type": "string", "description": "Absolute path of the project folder; optional."},
            "scope": {"type": "string", "enum": ["session", "project", "all"]},
            "period": {"type": "string", "enum": ["today", "week", "month", "all"], "default": "all"},
        },
    },
}

# Who asks, for the usage statistics: sent as request headers by the stdio shim (one run of it is one
# session), given to every tool as arguments of these names, and never part of a tool's schema.
IDENTITY_HEADERS = {"session": "x-memory-session", "client": "x-memory-client"}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    arguments: type[BaseModel]
    run: Callable[[Any], str]


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_result(text: str, failed: bool) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def _call(params: Any, tools: Mapping[str, Tool], error_text: Callable[[Exception], str],
          identity: Mapping[str, Any]) -> dict[str, Any] | str:  # fmt: skip
    """The result of `tools/call`, or the reason the request itself is invalid."""
    if not isinstance(params, dict) or not isinstance(params.get("name"), str):
        return "tools/call needs params.name"
    tool = tools.get(params["name"])
    if tool is None:
        return f"Unknown tool: {params['name']}"
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        return "params.arguments must be an object"
    # From here on every failure is the tool's own: the model reads it and can correct the call.
    try:
        request = tool.arguments.model_validate({**arguments, **identity})
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        return _tool_result(f"invalid arguments: {problems}", failed=True)
    try:
        return _tool_result(tool.run(request), failed=False)
    except Exception as exc:
        return _tool_result(error_text(exc), failed=True)


def handle(message: Any, tools: Mapping[str, Tool], error_text: Callable[[Exception], str],
           identity: Mapping[str, Any] | None = None) -> dict[str, Any] | None:  # fmt: skip
    """One JSON-RPC message in, its response out; None when the message asks for no response."""
    if isinstance(message, list):
        return _error(None, INVALID_REQUEST, "Invalid Request: batches are not supported")
    if not isinstance(message, dict):
        return _error(None, INVALID_REQUEST, "Invalid Request: not an object")
    request_id = message.get("id")
    if isinstance(request_id, bool) or not isinstance(request_id, str | int | None):
        return _error(None, INVALID_REQUEST, "Invalid Request: id must be a string or an integer")
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        if "method" not in message and ("result" in message or "error" in message):
            return None  # a client's response; this server sends no requests
        return _error(request_id, INVALID_REQUEST, "Invalid Request: needs jsonrpc \"2.0\" and a method")
    if "id" not in message:
        return None  # a notification
    if request_id is None:
        return _error(None, INVALID_REQUEST, "Invalid Request: id must be a string or an integer")

    result: dict[str, Any]
    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "memory-engine", "version": __version__},
            "instructions": INSTRUCTIONS,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {
            "tools": [{"name": t.name, "description": t.description, "inputSchema": t.schema} for t in tools.values()]
        }
    elif method == "tools/call":
        called = _call(message.get("params"), tools, error_text, identity or {})
        if isinstance(called, str):
            return _error(request_id, INVALID_PARAMS, called)
        result = called
    else:
        return _error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


# A question is at most 2 000 characters; nothing honest comes near this.
MAX_BODY = 1_000_000


def mount(app: FastAPI, tools: Sequence[Tool], error_text: Callable[[Exception], str]) -> None:
    by_name = {tool.name: tool for tool in tools}

    # Only POST is routed, so GET (a client asking for a stream) and DELETE get 405 with `Allow: POST`.
    @app.post("/mcp")
    async def post_mcp(request: Request) -> Response:
        body = await request.body()
        if len(body) > MAX_BODY:
            return JSONResponse(_error(None, INVALID_REQUEST, "Request too large"), status_code=413)
        try:
            message = json.loads(body)
        except (ValueError, RecursionError):
            return JSONResponse(_error(None, PARSE_ERROR, "Parse error"))
        version = request.headers.get("mcp-protocol-version")
        first = isinstance(message, dict) and message.get("method") == "initialize"
        if version not in (None, PROTOCOL_VERSION) and not first:
            text = f"Unsupported MCP-Protocol-Version {version}; this server speaks {PROTOCOL_VERSION}"
            return JSONResponse(_error(None, INVALID_REQUEST, text), status_code=400)
        # Off the event loop: a search indexes, embeds and may wait for the reranker.
        identity = {name: request.headers.get(header) for name, header in IDENTITY_HEADERS.items()}
        reply = await run_in_threadpool(handle, message, by_name, error_text, identity)
        return Response(status_code=202) if reply is None else JSONResponse(reply)
