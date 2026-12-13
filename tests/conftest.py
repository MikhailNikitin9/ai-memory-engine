from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from memory_engine.settings import Settings

FIXTURES = Path(__file__).parent / "fixtures"
CORPUS = FIXTURES / "corpus"
GRAPH = FIXTURES / "graph"
GRAPH_CONFIG = """
[graph]
path = "graph/graph.json"

[decisions]
index = "docs/DECISIONS.md"
bodies = "docs/decisions/*.md"
"""


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@localhost",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout.strip()


@pytest.fixture
def make_checkout(tmp_path: Path) -> Callable[..., Path]:
    """Copies the fixture corpus into a fresh git repository."""

    def make(name: str = "main") -> Path:
        root = (tmp_path / name).resolve()
        shutil.copytree(CORPUS, root)
        (root / "docs" / ".env.md").write_text(
            "# Environment\n\nNever indexed because of the built-in pattern. Marker: walrus-cobalt-env. "
            + "Padding so the text would be a chunk of its own. " * 4
        )
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "fixture corpus")
        return root

    return make


@pytest.fixture
def make_graph_checkout(make_checkout: Callable[..., Path]) -> Callable[..., Path]:
    """The fixture corpus plus a code graph export, the code it describes and a decision log.

    The export names the commit it was built at, as a real one does; `built_at_commit=False` leaves it out.
    """

    def make(name: str = "main", built_at_commit: bool = True) -> Path:
        root = make_checkout(name)
        shutil.copytree(GRAPH, root, dirs_exist_ok=True)
        with (root / "memory.toml").open("a") as config:
            config.write(GRAPH_CONFIG)
        export = root / "graph" / "graph.json"
        export.rename(root.parent / f"{name}-graph.json")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "code and decisions")
        (root.parent / f"{name}-graph.json").rename(export)
        if built_at_commit:
            data = json.loads(export.read_text())
            data["built_at_commit"] = git(root, "rev-parse", "HEAD")
            export.write_text(json.dumps(data))
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "graph")
        return root

    return make


@pytest.fixture(scope="session")
def test_database() -> Iterator[str]:
    """A throw-away database in the engine's own Postgres; tests are skipped when it is down."""
    psycopg = pytest.importorskip("psycopg")
    settings = Settings()
    name = f"memory_test_{uuid.uuid4().hex[:10]}"
    try:
        admin = psycopg.connect(settings.conninfo(), autocommit=True)
    except Exception as exc:  # no credentials or no container
        pytest.skip(f"the engine's Postgres is not running (bin/up): {exc}")
    admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield name
    finally:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


@pytest.fixture(scope="session")
def db(test_database: str) -> Iterator[object]:
    from memory_engine.adapters.postgres.db import Database

    settings = Settings()
    database = Database(settings.conninfo(test_database))
    database.migrate(settings.sql_dir)
    yield database
    database.close()


@pytest.fixture
def client(db: object, tmp_path: Path) -> Iterator[object]:
    from fastapi.testclient import TestClient

    from memory_engine.api.rest import create_app

    db.execute("TRUNCATE projects CASCADE")  # type: ignore[attr-defined]  # each test starts empty
    config = tmp_path / "config"
    config.mkdir()
    (config / "token").write_text("test-token\n")
    app = create_app(Settings(config_dir=config), database=db)  # type: ignore[arg-type]
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as test_client:
        yield test_client


@pytest.fixture
def embedder() -> object:
    from fakes import FakeEmbedder

    return FakeEmbedder()


@pytest.fixture
def meaning_client(db: object, tmp_path: Path, embedder: object) -> Iterator[object]:
    """The service with a fake embedding provider in place of the model."""
    from fastapi.testclient import TestClient

    from memory_engine.api.rest import create_app

    db.execute("TRUNCATE projects CASCADE")  # type: ignore[attr-defined]
    db.execute("TRUNCATE embeddings")  # type: ignore[attr-defined]
    config = tmp_path / "config"
    config.mkdir()
    (config / "token").write_text("test-token\n")
    app = create_app(Settings(config_dir=config), database=db, embedder=embedder)  # type: ignore[arg-type]
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as test_client:
        yield test_client

