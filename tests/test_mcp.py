"""MCP: the protocol on its own, the `/mcp` route of the service, and the stdio shim."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from memory_engine.api import mcp
from memory_engine.api.rest import SearchRequest, StatsRequest, StatusRequest, error_reply
from memory_engine.cli import mcp_stdio
from memory_engine.cli.client import Client
from memory_engine.errors import EngineError
from memory_engine.settings import Settings


class EchoArguments(BaseModel):
    text: str


class NoArguments(BaseModel):
    pass


def _fail(_: Any) -> str:
    raise EngineError("no memory.toml in /nowhere")


TOOLS = {
    "echo": mcp.Tool("echo", "says it back", {"type": "object"}, EchoArguments, lambda req: f"said {req.text}"),
    "broken": mcp.Tool("broken", "always fails", {"type": "object"}, NoArguments, _fail),
}


def rpc(method: str, params: Any = None, request_id: Any = 1) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def handle(message: Any) -> Any:
    return mcp.handle(message, TOOLS, lambda exc: error_reply(exc)[1])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# --- the protocol, no service -------------------------------------------------------------------------


def test_initialize_names_the_version_and_the_tools_capability() -> None:
    reply = handle(rpc("initialize", {"protocolVersion": "2099-01-01", "capabilities": {}, "clientInfo": {}}))
    assert reply["id"] == 1 and reply["jsonrpc"] == "2.0"
    assert reply["result"]["protocolVersion"] == mcp.PROTOCOL_VERSION == "2025-06-18"
    assert "tools" in reply["result"]["capabilities"]
    assert reply["result"]["serverInfo"]["name"] == "memory-engine"


def test_notifications_and_client_responses_get_no_reply() -> None:
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert handle({"jsonrpc": "2.0", "id": 4, "result": {}}) is None


def test_ping_and_string_ids() -> None:
    assert handle(rpc("ping", request_id="a-1")) == {"jsonrpc": "2.0", "id": "a-1", "result": {}}


def test_tool_call_returns_text_and_engine_errors_are_tool_errors() -> None:
    ok = handle(rpc("tools/call", {"name": "echo", "arguments": {"text": "hello"}}))
    assert ok["result"] == {"content": [{"type": "text", "text": "said hello"}], "isError": False}
    failed = handle(rpc("tools/call", {"name": "broken"}))
    assert failed["result"] == {"content": [{"type": "text", "text": "no memory.toml in /nowhere"}], "isError": True}
    wrong = handle(rpc("tools/call", {"name": "echo", "arguments": {}}))
    assert wrong["result"]["isError"] is True
    assert wrong["result"]["content"][0]["text"].startswith("invalid arguments: text:")


@pytest.mark.parametrize(
    ("message", "code"),
    [
        (rpc("tools/call", {"name": "nothing_like_it"}), mcp.INVALID_PARAMS),
        (rpc("tools/call"), mcp.INVALID_PARAMS),
        (rpc("tools/call", {"name": "echo", "arguments": "text"}), mcp.INVALID_PARAMS),
        (rpc("resources/list"), mcp.METHOD_NOT_FOUND),
        ({"id": 1, "method": "ping"}, mcp.INVALID_REQUEST),
        ({"jsonrpc": "2.0", "id": 1}, mcp.INVALID_REQUEST),
        ({"jsonrpc": "2.0", "id": None, "method": "ping"}, mcp.INVALID_REQUEST),
        ({"jsonrpc": "2.0", "id": {"a": 1}, "method": "ping"}, mcp.INVALID_REQUEST),
        ([rpc("ping")], mcp.INVALID_REQUEST),
        ("ping", mcp.INVALID_REQUEST),
    ],
)
def test_unknown_tool_and_malformed_requests_are_json_rpc_errors(message: Any, code: int) -> None:
    reply = handle(message)
    assert reply["error"]["code"] == code and reply["error"]["message"]
    assert "result" not in reply


def test_tool_schemas_name_exactly_the_arguments_of_the_rest_requests() -> None:
    for tool, request in ((mcp.SEARCH, SearchRequest), (mcp.STATUS, StatusRequest), (mcp.STATS, StatsRequest)):
        # Who asks comes from the request headers, never from the model: no schema names it.
        fields = {field.alias or name for name, field in request.model_fields.items()} - set(mcp.IDENTITY_HEADERS)
        required = {field.alias or name for name, field in request.model_fields.items() if field.is_required()}
        assert set(tool["schema"]["properties"]) == fields
        assert set(tool["schema"].get("required", [])) == required


# --- the stdio shim, no service -----------------------------------------------------------------------


def run_shim(settings: Settings, *messages: Any) -> list[dict[str, Any]]:
    lines = [m if isinstance(m, bytes) else json.dumps(m).encode() for m in messages]
    out = io.BytesIO()
    mcp_stdio.serve(Client(settings), io.BytesIO(b"\n".join(lines) + b"\n"), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_shim_with_the_service_down_answers_with_the_fallback(tmp_path: Path) -> None:
    (tmp_path / "token").write_text("t\n")
    # No bin/up under this home and nothing listens on the port: starting the service must fail.
    settings = Settings(config_dir=tmp_path, home=tmp_path, port=free_port())
    replies = run_shim(
        settings,
        b"{not json",
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        rpc("tools/call", {"name": "memory_search", "arguments": {"checkout": "/x", "query": "q"}}, 2),
        rpc("tools/list", request_id=3),
    )
    assert [r["id"] for r in replies] == [None, 2, 3]
    assert replies[0]["error"]["code"] == mcp.PARSE_ERROR
    assert replies[1]["result"]["isError"] is True
    text = replies[1]["result"]["content"][0]["text"]
    assert text.startswith("memory service unavailable") and "fall back to grep" in text and "\n" not in text
    assert "fall back to grep" in replies[2]["error"]["message"]


# --- the service --------------------------------------------------------------------------------------

db_only = pytest.mark.db


def post(client: Any, message: Any, **kwargs: Any) -> Any:
    response = client.post("/mcp", json=message, **kwargs)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    return response.json()


@db_only
def test_handshake_and_tool_list_over_http(client: Any) -> None:
    hello = post(client, rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}))
    assert hello["result"]["protocolVersion"] == "2025-06-18"
    done = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert done.status_code == 202 and done.content == b""
    tools = {t["name"]: t for t in post(client, rpc("tools/list", request_id=2))["result"]["tools"]}
    assert set(tools) == {"memory_search", "memory_status", "memory_remember", "memory_stats"}
    schema = tools["memory_search"]["inputSchema"]
    assert schema["type"] == "object" and schema["required"] == ["checkout", "query"]
    assert set(schema["properties"]) == {"checkout", "query", "preset", "history", "in", "budget", "rerank",
                                         "detail"}  # fmt: skip
    assert tools["memory_status"]["inputSchema"]["type"] == "object"
    assert all(t["description"] for t in tools.values())


@db_only
def test_memory_search_returns_the_text_the_cli_prints(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    question = "How long can a reader keep a borrowed book?"
    arguments = {"checkout": str(root), "query": question, "in": "docs/", "budget": 600}
    result = post(client, rpc("tools/call", {"name": "memory_search", "arguments": arguments}))["result"]
    assert result["isError"] is False and [c["type"] for c in result["content"]] == ["text"]
    text = result["content"][0]["text"]
    rest = client.post("/search", json=arguments).json()
    assert "docs/lending.md" in text and "21 days" in text
    # The same answer as REST, header and notes included; only the timings in the header differ.
    assert text.splitlines()[0].split(" · ")[:2] == rest["text"].splitlines()[0].split(" · ")[:2]
    assert [f["path"] for f in rest["fragments"]] == [p for p in (f["path"] for f in rest["fragments"]) if p in text]
    assert not text.lstrip().startswith("{")


@db_only
def test_memory_status_mirrors_the_status_route(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    client.post("/search", json={"checkout": str(root), "query": "loan period"})
    result = post(client, rpc("tools/call", {"name": "memory_status", "arguments": {"checkout": str(root)}}))["result"]
    status = json.loads(result["content"][0]["text"])
    rest = client.post("/status", json={"checkout": str(root)}).json()
    assert result["isError"] is False
    assert set(status) == set(rest) and status["checkout"]["root"] == rest["checkout"]["root"] == str(root)
    without = post(client, rpc("tools/call", {"name": "memory_status"}))["result"]
    assert without["isError"] is False and json.loads(without["content"][0]["text"])["checkout"] is None


@db_only
def test_engine_error_is_a_tool_error_with_the_text_rest_gives(client: Any, tmp_path: Path) -> None:
    arguments = {"checkout": str(tmp_path / "no-project"), "query": "anything"}
    rest = client.post("/search", json=arguments)
    assert rest.status_code == 400
    result = post(client, rpc("tools/call", {"name": "memory_search", "arguments": arguments}))["result"]
    assert result == {"content": [{"type": "text", "text": rest.json()["error"]}], "isError": True}
    bad = post(client, rpc("tools/call", {"name": "memory_search", "arguments": {**arguments, "budget": 5}}))
    assert bad["result"]["isError"] is True and "budget" in bad["result"]["content"][0]["text"]


@db_only
def test_token_origin_and_method_rules_are_those_of_rest(client: Any) -> None:
    ping = rpc("ping")
    assert client.post("/mcp", json=ping, headers={"Authorization": ""}).status_code == 401
    assert client.post("/mcp", json=ping, headers={"Authorization": "Bearer wrong"}).status_code == 401
    refused = client.post("/mcp", json=ping, headers={"Origin": "http://example.test"})
    assert refused.status_code == 403 and "Origin" in refused.json()["error"]
    same_host = client.post("/mcp", json=ping, headers={"Origin": "http://127.0.0.1:8460"})
    assert same_host.status_code == 403
    stream = client.get("/mcp", headers={"Accept": "text/event-stream"})
    assert stream.status_code == 405 and stream.headers["allow"] == "POST"
    assert client.delete("/mcp").status_code == 405
    assert client.get("/mcp", headers={"Authorization": ""}).status_code == 401


@db_only
def test_malformed_bodies_and_foreign_protocol_versions(client: Any) -> None:
    broken = client.post("/mcp", content=b"{not json", headers={"Content-Type": "application/json"})
    nested = client.post("/mcp", content=b"[" * 100_000, headers={"Content-Type": "application/json"})
    assert nested.status_code == 200 and nested.json()["error"]["code"] == -32700
    huge = client.post("/mcp", content=b" " * 1_000_001, headers={"Content-Type": "application/json"})
    assert huge.status_code == 413
    assert broken.status_code == 200 and broken.json()["error"]["code"] == mcp.PARSE_ERROR
    assert post(client, [rpc("ping")])["error"]["code"] == mcp.INVALID_REQUEST
    assert post(client, rpc("tools/call", {"name": "memory_forget"}))["error"]["code"] == mcp.INVALID_PARAMS
    assert post(client, rpc("ping"), headers={"MCP-Protocol-Version": "2025-06-18"})["result"] == {}
    old = client.post("/mcp", json=rpc("ping"), headers={"MCP-Protocol-Version": "2024-11-05"})
    assert old.status_code == 400 and "2025-06-18" in old.json()["error"]["message"]
    # A client may name its own latest version while it is still asking which one to speak.
    hello = post(client, rpc("initialize", {"protocolVersion": "2099-01-01"}),
                 headers={"MCP-Protocol-Version": "2099-01-01"})  # fmt: skip
    assert hello["result"]["protocolVersion"] == "2025-06-18"


@db_only
def test_stdio_shim_round_trip_against_a_listening_service(
    db: Any, tmp_path: Path, make_checkout: Callable[..., Path]
) -> None:
    import uvicorn

    from memory_engine.api.rest import create_app

    db.execute("TRUNCATE projects CASCADE")
    root = make_checkout()
    config = tmp_path / "config"
    config.mkdir()
    (config / "token").write_text("shim-token\n")
    port = free_port()
    app = create_app(Settings(config_dir=config, port=port), database=db)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        arguments = {"checkout": str(root), "query": "How long can a reader keep a borrowed book?"}
        messages = [
            rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "test-client"}}, 1),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            rpc("tools/list", request_id=2),
            rpc("tools/call", {"name": "memory_search", "arguments": arguments}, 3),
            rpc("tools/call", {"name": "memory_search", "arguments": {**arguments, "checkout": str(tmp_path)}}, 4),
            rpc("tools/call", {"name": "memory_forget"}, 5),
            rpc("tools/call", {"name": "memory_stats", "arguments": {}}, 6),
        ]
        env = {**os.environ, "MEMORY_ENGINE_CONFIG_DIR": str(config), "MEMORY_ENGINE_PORT": str(port)}
        done = subprocess.run(
            [sys.executable, "-m", "memory_engine.cli.main", "mcp"],
            input="".join(json.dumps(m) + "\n" for m in messages).encode(),
            capture_output=True, env=env, timeout=120, check=False,
        )  # fmt: skip
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    assert done.returncode == 0, done.stderr.decode()
    # Standard output is the protocol and nothing else: every line is one JSON-RPC reply.
    replies = [json.loads(line) for line in done.stdout.decode().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 5, 6]
    assert all(r["jsonrpc"] == "2.0" for r in replies)
    assert replies[0]["result"]["protocolVersion"] == "2025-06-18"
    assert {t["name"] for t in replies[1]["result"]["tools"]} == {"memory_search", "memory_status",
                                                                 "memory_remember", "memory_stats"}  # fmt: skip
    assert replies[2]["result"]["isError"] is False
    assert "docs/lending.md" in replies[2]["result"]["content"][0]["text"]
    assert replies[3]["result"]["isError"] is True and "memory.toml" in replies[3]["result"]["content"][0]["text"]
    assert replies[4]["error"]["code"] == mcp.INVALID_PARAMS
    # One run of the shim is one session: its one answered search is what `memory_stats` counts.
    counted = replies[5]["result"]["content"][0]["text"].splitlines()
    assert counted[0].startswith("# memory engine · this session (since ") and counted[1].startswith("queries 1 ·")
    logged = db.fetch("SELECT session, client FROM query_log")
    assert len(logged) == 1 and logged[0]["client"] == "test-client" and len(logged[0]["session"]) == 32
    assert "shim-token" not in done.stdout.decode() + done.stderr.decode()
