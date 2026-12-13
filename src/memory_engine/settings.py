"""Where the service listens and where its generated credentials live. Nothing project-specific."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from memory_engine.errors import ConfigError

HOST = "127.0.0.1"  # local listeners only; deliberately not configurable


def _config_dir() -> Path:
    return Path(os.environ.get("MEMORY_ENGINE_CONFIG_DIR", "~/.config/memory-engine")).expanduser()


def _home() -> Path:
    return Path(os.environ.get("MEMORY_ENGINE_HOME", Path(__file__).resolve().parents[2]))


@dataclass(frozen=True)
class Settings:
    config_dir: Path = field(default_factory=_config_dir)
    home: Path = field(default_factory=_home)
    port: int = field(default_factory=lambda: int(os.environ.get("MEMORY_ENGINE_PORT", "8460")))
    db_port: int = field(default_factory=lambda: int(os.environ.get("MEMORY_ENGINE_DB_PORT", "5460")))
    db_name: str = field(default_factory=lambda: os.environ.get("MEMORY_ENGINE_DB_NAME", "memory"))
    # A model stops after this long without use.
    model_idle_seconds: float = field(
        default_factory=lambda: float(os.environ.get("MEMORY_ENGINE_MODEL_IDLE_SECONDS", "900"))
    )
    # A session note lives this long unless pinned.
    note_days: float = field(default_factory=lambda: float(os.environ.get("MEMORY_ENGINE_NOTE_DAYS", "30")))
    db_user: str = "memory"
    container: str = "memory-engine"

    def _secret(self, name: str) -> str:
        path = self.config_dir / name
        try:
            value = path.read_text().strip()
        except OSError as exc:
            raise ConfigError(f"{path} is missing; run bin/up") from exc
        if not value:
            raise ConfigError(f"{path} is empty; remove it and run bin/up")
        return value

    def token(self) -> str:
        return self._secret("token")

    def conninfo(self, db_name: str | None = None) -> str:
        return (
            f"host={HOST} port={self.db_port} dbname={db_name or self.db_name} user={self.db_user} "
            f"password={self._secret('db_password')} connect_timeout=5"
        )

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"

    @property
    def sql_dir(self) -> Path:
        return self.home / "sql"
