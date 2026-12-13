"""`mem mcp` — MCP over stdin and stdout for clients without HTTP.

One JSON-RPC message per line in, one per line out; each request goes to the service's `/mcp` with the local
token. Standard output carries the protocol and nothing else.
"""

from __future__ import annotations

import json
from typing import Any, BinaryIO

from memory_engine.cli.client import Client, ServiceDown, down_text
from memory_engine.errors import EngineError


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


def serve(client: Client, stdin: BinaryIO, stdout: BinaryIO) -> None:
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
                reply = reply_to(client, message)
        stdout.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        stdout.flush()
