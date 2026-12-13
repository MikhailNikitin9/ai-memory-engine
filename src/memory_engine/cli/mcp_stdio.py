"""`mem mcp` — MCP over stdin and stdout for clients without HTTP.

One JSON-RPC message per line in, one per line out; each request goes to the service's `/mcp` with the local
token. Standard output carries the protocol and nothing else.

One run of the shim is one session: it makes a random id when it starts, learns the client's name from
`initialize`, and sends both with every request, so the service can count what this session asked.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, BinaryIO

from memory_engine.cli.client import Client, ServiceDown, down_text
from memory_engine.errors import EngineError
from memory_engine.pipeline.stats import EVAL_CLIENT, label

SESSION_HEADER, CLIENT_HEADER = "X-Memory-Session", "X-Memory-Client"


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def reply_to(client: Client, message: dict[str, Any]) -> dict[str, Any]:
    try:
        return client.call("POST", "/mcp", message)
    except ServiceDown as exc:
        text = down_text(exc)
    except EngineError as exc:
        text = str(exc)
    # The service did not answer: a tool call still gets a result the model reads, with the fallback in it.
    if message.get("method") == "tools/call":
        result = {"content": [{"type": "text", "text": text}], "isError": True}
        return {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
    return _error(message.get("id"), -32000, text)


def _client_name(message: dict[str, Any]) -> str | None:
    params = message.get("params")
    info = params.get("clientInfo") if isinstance(params, dict) else None
    name = label(info.get("name")) if isinstance(info, dict) else None
    return None if name == EVAL_CLIENT else name  # that name is kept for control runs, which are not counted


def serve(client: Client, stdin: BinaryIO, stdout: BinaryIO) -> None:
    client.headers[SESSION_HEADER] = uuid.uuid4().hex
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = _error(None, -32700, "Parse error")
        else:
            if not isinstance(message, dict):
                reply = _error(None, -32600, "Invalid Request: one JSON object per line")
            elif "id" not in message or "method" not in message:
                continue  # a notification or a response: the service keeps no session, nothing to forward
            else:
                name = _client_name(message) if message.get("method") == "initialize" else None
                if name:
                    client.headers[CLIENT_HEADER] = name
                reply = reply_to(client, message)
        stdout.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        stdout.flush()
