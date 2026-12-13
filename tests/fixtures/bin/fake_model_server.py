"""Stands in for `llama-server` in tests: /health, /v1/embeddings and /v1/rerank on 127.0.0.1, no model.

A text longer than --max-chars is refused, the way a real server refuses a text longer than its context.
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--dimension", type=int, default=8)
parser.add_argument("--max-chars", type=int, default=1000)
parser.add_argument("--drop-rerank", action="store_true", help="close the connection in the middle of a rerank answer")
args = parser.parse_args()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._send(200 if self.path == "/health" else 404, {"status": "ok"})

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/rerank" and args.drop_rerank:
            self.send_response(200)
            self.send_header("Content-Length", "500")
            self.end_headers()
            self.wfile.write(b'{"results": [')
            self.close_connection = True
            return
        if self.path == "/v1/rerank":
            # A candidate scores the share of the question's words it holds; results come best first.
            words = body["query"].lower().split()
            results = [{"index": i, "relevance_score": sum(w in d.lower() for w in words) / len(words)}
                       for i, d in enumerate(body["documents"])]  # fmt: skip
            self._send(200, {"results": sorted(results, key=lambda r: -r["relevance_score"])})
            return
        texts = body["input"]
        if any(len(t) > args.max_chars for t in texts):
            self._send(400, {"error": "input is too large"})
            return
        data = [{"index": i, "embedding": [float(len(t))] + [1.0] * (args.dimension - 1)}
                for i, t in enumerate(texts)]  # fmt: skip
        self._send(200, {"data": data})

    def log_message(self, *_: object) -> None:
        pass


HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
