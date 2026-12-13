"""The dependency rule (README, Architecture), checked on the source tree."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).parent.parent / "src" / "memory_engine"
DRIVERS = ("psycopg", "psycopg_pool")


def imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_domain_and_pipeline_import_nothing_from_adapters_or_api() -> None:
    for layer in ("domain", "pipeline", "ports"):
        for path in (SRC / layer).rglob("*.py"):
            for name in imports(path):
                assert not name.startswith(("memory_engine.adapters", "memory_engine.api", "memory_engine.cli")), (
                    f"{path.relative_to(SRC)} imports {name}"
                )


def test_only_the_postgres_adapter_imports_the_database_driver() -> None:
    for path in SRC.rglob("*.py"):
        if "adapters/postgres" in path.as_posix():
            continue
        for name in imports(path):
            assert name.split(".")[0] not in DRIVERS, f"{path.relative_to(SRC)} imports {name}"


def test_no_project_specifics_in_the_engine() -> None:
    # The engine knows no project: names and paths of real projects come from their memory.toml.
    # A developer may list the names of their own projects, one per line, in a local file that is not
    # in the repository; a home-folder path is never right.
    local = SRC.parent.parent / "private" / "forbidden-words.txt"
    words = local.read_text().split() if local.is_file() else []
    forbidden = ("/users/", "/home/", *(w.lower() for w in words))
    for path in [*SRC.rglob("*.py"), *(SRC.parent.parent / "sql").glob("*.sql"),
                 *(SRC.parent.parent / "bin").iterdir(), SRC.parent.parent / "compose.yml"]:  # fmt: skip
        text = path.read_text().lower()
        for word in forbidden:
            assert word not in text, f"{path.name} mentions {word!r}"
