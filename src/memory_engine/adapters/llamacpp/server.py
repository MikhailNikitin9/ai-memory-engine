"""One `llama-server` child process: started on first use, stopped after a while without use."""

from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from memory_engine.errors import LegUnavailable

HOST = "127.0.0.1"  # the model listens locally only


class ModelRequestError(Exception):
    """The model server refused one request (for example a text longer than its context)."""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def rss_bytes(pid: int) -> int:
    done = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, check=False)
    try:
        return int(done.stdout.decode().strip()) * 1024
    except ValueError:
        return 0


class ModelServer:
    def __init__(
        self,
        command: Callable[[int], list[str]],
        *,
        idle_seconds: float,
        pid_file: Path | None = None,
        log_file: Path | None = None,
        api_key: str | None = None,
        start_timeout: float = 120.0,
    ) -> None:
        self._command = command
        self.idle_seconds = idle_seconds
        self._pid_file = pid_file
        self._log_file = log_file
        self._api_key = api_key
        self._start_timeout = start_timeout
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._port = 0
        self._active = 0
        self._last_used = 0.0
        self._watcher: threading.Thread | None = None
        self._closed = threading.Event()
        self.loads = 0
        self.unloads = 0
        self.last_load_ms = 0.0
        self.peak_rss_bytes = 0

    # --- state -----------------------------------------------------------------------------------------

    @property
    def pid(self) -> int | None:
        process = self._process
        return process.pid if process is not None and process.poll() is None else None

    @property
    def running(self) -> bool:
        return self.pid is not None

    def rss(self) -> int:
        pid = self.pid
        now = rss_bytes(pid) if pid else 0
        self.peak_rss_bytes = max(self.peak_rss_bytes, now)
        return now

    # --- lifecycle -------------------------------------------------------------------------------------

    def _healthy(self) -> bool:
        try:
            with self._open("GET", "/health", None, 2.0) as response:
                return bool(response.status == 200)
        except (OSError, ValueError):
            return False

    def _reap_stale(self) -> None:
        # A model left behind by a service that was killed would hold its memory for ever.
        if self._pid_file is None or not self._pid_file.is_file():
            return
        try:
            pid = int(self._pid_file.read_text().strip())
            command = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, check=False)
            if b"llama-server" in command.stdout:
                os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass
        self._pid_file.unlink(missing_ok=True)

    def _start(self) -> None:
        self._reap_stale()
        started = time.perf_counter()
        self._port = _free_port()
        command = self._command(self._port)
        log: Any = subprocess.DEVNULL
        if self._log_file is not None:
            log = self._log_file.open("ab")
        try:
            self._process = subprocess.Popen(command, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
        except OSError as exc:
            raise LegUnavailable(f"the model server did not start: {exc}") from exc
        finally:
            if self._log_file is not None:
                log.close()
        if self._pid_file is not None:
            self._pid_file.write_text(f"{self._process.pid}\n")
        deadline = time.monotonic() + self._start_timeout
        while not self._healthy():
            if self._process.poll() is not None or time.monotonic() > deadline:
                self._stop()
                raise LegUnavailable(f"the model server did not become ready; see {self._log_file or 'its output'}")
            time.sleep(0.05)
        self.loads += 1
        self.last_load_ms = (time.perf_counter() - started) * 1000
        if self._watcher is None and self.idle_seconds > 0:
            self._watcher = threading.Thread(target=self._watch, name="model-idle", daemon=True)
            self._watcher.start()

    def _stop(self) -> None:
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        # Cleared only now: `running` must not turn false while the process still holds its memory.
        self._process = None
        if self._pid_file is not None:
            self._pid_file.unlink(missing_ok=True)

    def _watch(self) -> None:
        while not self._closed.wait(min(max(self.idle_seconds / 4, 0.05), 15.0)):
            with self._lock:
                idle = time.monotonic() - self._last_used
                if self.running and self._active == 0 and idle >= self.idle_seconds:
                    self.rss()
                    self.unloads += 1
                    self._stop()

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def close(self) -> None:
        self._closed.set()
        self.stop()

    # --- requests --------------------------------------------------------------------------------------

    def _open(self, method: str, path: str, body: Any, timeout: float) -> Any:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"http://{HOST}:{self._port}{path}", data=data, headers=headers, method=method)
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)

    def request(self, path: str, body: Any, timeout: float = 300.0) -> Any:
        """POSTs to the model server, starting it first when it is not running."""
        with self._lock:
            if not self.running:
                self._start()
            self._active += 1
            self._last_used = time.monotonic()
        try:
            with self._open("POST", path, body, timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise ModelRequestError(f"HTTP {exc.code}: {exc.read()[:300].decode(errors='replace')}") from exc
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # HTTPException: the server died in the middle of its answer; that is not an OSError.
            raise LegUnavailable(f"the model server does not answer: {exc}") from exc
        finally:
            with self._lock:
                self._active -= 1
                self._last_used = time.monotonic()
