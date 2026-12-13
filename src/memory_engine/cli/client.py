"""HTTP client of the CLI. Starts the service once if it is down."""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

from memory_engine.errors import ConfigError, EngineError
from memory_engine.settings import Settings

EXIT_DOWN = 3


class ServiceDown(Exception):
    pass


def down_text(exc: ServiceDown) -> str:
    return f"memory service unavailable ({exc}); fall back to grep (rg -n '<words>' <docs>)"


class Client:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.headers: dict[str, str] = {}  # sent with every request

    def _call(self, method: str, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        try:
            headers = {"Authorization": f"Bearer {self.settings.token()}", "Content-Type": "application/json",
                       **self.headers}  # fmt: skip
        except ConfigError as exc:
            raise ServiceDown(str(exc)) from exc
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.settings.url + path, data=data, headers=headers, method=method)
        # A local service: never through a proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                return dict(json.loads(response.read()))
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read()).get("error", "")
            except ValueError:
                message = ""
            if exc.code == 503:
                raise ServiceDown(message or "service degraded") from exc
            raise EngineError(message or f"HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise ServiceDown(str(exc)) from exc

    def _up(self) -> bool:
        script = self.settings.home / "bin" / "up"
        if not script.is_file():
            return False
        try:
            done = subprocess.run([str(script)], capture_output=True, timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, *,
             timeout: float = 600, start: bool = True) -> dict[str, Any]:  # fmt: skip
        try:
            return self._call(method, path, body, timeout)
        except ServiceDown:
            if not start:
                raise
        print("memory service is down; trying bin/up ...", file=sys.stderr)
        if self._up():
            return self._call(method, path, body, timeout)
        raise ServiceDown("bin/up failed")
