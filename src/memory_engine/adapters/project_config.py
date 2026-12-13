"""Loads a project's `memory.toml`."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from memory_engine.domain.config import ProjectConfig
from memory_engine.errors import ConfigError

FILE_NAME = "memory.toml"
# A project may keep everything of the engine in one folder of its own; the paths inside the file are
# relative to the project root either way.
FOLDER = ".memory"


def settings_file(root: str | Path) -> Path | None:
    """The project's settings file: in its root, or in its `.memory` folder."""
    for path in (Path(root) / FILE_NAME, Path(root) / FOLDER / FILE_NAME):
        if path.is_file():
            return path
    return None


def _strings(table: dict[str, Any], key: str, where: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    value = table.get(key)
    if value is None:
        return default
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: `{key}` must be a list of strings")
    return tuple(value)


def _optional(table: dict[str, Any], key: str) -> str | None:
    value = table.get(key)
    return str(value) if value else None


def load(root: str | Path) -> ProjectConfig:
    path = settings_file(root) or Path(root) / FILE_NAME
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(
            f"{path} not found; a project joins with a {FILE_NAME} in its root or in its {FOLDER}/ folder"
        ) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    project = data.get("project") or {}
    name = project.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"{path}: [project] name is required")
    documents = data.get("documents") or {}
    roots = _strings(documents, "roots", str(path), (".",))
    for r in roots:
        if Path(r).is_absolute() or ".." in Path(r).parts:
            raise ConfigError(f"{path}: root {r!r} must stay inside the project")
    graph = data.get("graph") or {}
    decisions = data.get("decisions") or {}
    evaluation = data.get("eval") or {}
    return ProjectConfig(
        name=name.strip(),
        roots=roots,
        exclude=_strings(documents, "exclude", str(path)),
        history=_strings(documents, "history", str(path)),
        never=_strings(documents, "never", str(path)),
        graph_path=_optional(graph, "path"),
        decisions_index=_optional(decisions, "index"),
        decisions_bodies=_optional(decisions, "bodies"),
        eval_questions=_optional(evaluation, "questions"),
    )


def find_root(start: str | Path) -> Path | None:
    """The nearest directory at or above `start` that holds a `memory.toml`, itself or in its `.memory` folder."""
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        # Inside the settings folder itself, the project is the folder above it.
        if folder.name != FOLDER and settings_file(folder) is not None:
            return folder
    return None
