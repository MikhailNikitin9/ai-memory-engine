from __future__ import annotations

import socket
from pathlib import Path

import pytest

from memory_engine.cli import main as cli
from memory_engine.cli.client import Client
from memory_engine.settings import Settings


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_service_down_exits_3_and_names_the_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "token").write_text("t\n")
    (tmp_path / "memory.toml").write_text('[project]\nname = "x"\n')
    # No bin/up under this home and nothing listens on the port: starting the service must fail.
    settings = Settings(config_dir=tmp_path, home=tmp_path, port=free_port())
    monkeypatch.setattr(cli, "Client", lambda: Client(settings))
    code = cli.main(["search", "anything", "--checkout", str(tmp_path)])
    err = capsys.readouterr().err.strip().splitlines()
    assert code == 3
    assert "fall back to grep" in err[-1] and "\n" not in err[-1]


def test_no_memory_toml_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["search", "anything", "--checkout", str(tmp_path)]) == 2
    assert "memory.toml" in capsys.readouterr().err
