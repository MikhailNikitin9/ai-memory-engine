from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from memory_engine.adapters import project_config
from memory_engine.adapters.sources.globs import matches
from memory_engine.adapters.sources.markdown import MarkdownSource
from memory_engine.errors import ConfigError, SourceError


def test_glob_rules() -> None:
    assert matches("docs/archive/a/b.md", ["docs/archive/**"])
    assert not matches("docs/archived.md", ["docs/archive/**"])
    assert matches("LOG.md", ["**/LOG.md"]) and matches("a/b/LOG.md", ["**/LOG.md"])
    assert matches("notes/week-log.md", ["*-log.md"]) and not matches("notes/logbook.md", ["*-log.md"])
    assert matches(".env.local/readme.md", [".env*"]) and matches("a/.env", [".env*"])
    assert not matches("docs/a/b.md", ["docs/*.md"]) and matches("docs/b.md", ["docs/*.md"])


def test_project_config(make_checkout: Callable[..., Path], tmp_path: Path) -> None:
    root = make_checkout()
    config = project_config.load(root)
    assert config.name == "fixture-library" and config.roots == ("docs", "README.md", "credentials")
    assert config.eval_questions == "memory-eval.yml" and config.graph_path is None
    assert project_config.find_root(root / "docs" / "guides") == root
    with pytest.raises(ConfigError, match="not found"):
        project_config.load(tmp_path)
    (tmp_path / "memory.toml").write_text('[project]\nname = "x"\n[documents]\nroots = ["../other"]\n')
    with pytest.raises(ConfigError, match="inside the project"):
        project_config.load(tmp_path)
    (tmp_path / "memory.toml").write_text("[project]\n")
    with pytest.raises(ConfigError, match="name is required"):
        project_config.load(tmp_path)


def test_project_settings_may_live_in_their_own_folder(make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    (root / ".memory").mkdir()
    (root / "memory.toml").rename(root / ".memory" / "memory.toml")
    # Same project, same roots: the paths in the file are relative to the project root, not to the folder.
    config = project_config.load(root)
    assert config.name == "fixture-library" and config.roots == ("docs", "README.md", "credentials")
    assert project_config.find_root(root / "docs" / "guides") == root
    assert project_config.find_root(root / ".memory") == root
    # A file in the root wins over the folder.
    (root / "memory.toml").write_text('[project]\nname = "in-root"\n')
    assert project_config.load(root).name == "in-root"


def test_markdown_source_lists_what_git_lists(make_checkout: Callable[..., Path], tmp_path: Path) -> None:
    root = make_checkout()
    (root / ".gitignore").write_text("docs/ignored.md\n")
    (root / "docs" / "ignored.md").write_text("# Ignored by git\n")
    (root / "docs" / "new.md").write_text("# New and untracked\n")
    (root / "docs" / "data.txt").write_text("not markdown\n")
    source = MarkdownSource()
    files = {f.path: f for f in source.list(str(root), project_config.load(root))}
    assert set(files) == {
        "README.md", "docs/LOG.md", "docs/api.md", "docs/architecture.md", "docs/archive/old-lending.md",
        "docs/guides/import.md", "docs/lending.md", "docs/new.md", "docs/sessions.md",
    }  # fmt: skip  -- no credentials/, no .env.md, no drafts/, nothing git ignores
    assert files["docs/LOG.md"].status == "history" and files["docs/archive/old-lending.md"].status == "history"
    assert files["docs/lending.md"].status == "current"
    loaded = source.load(str(root), files["docs/guides/import.md"])
    assert len(loaded.chunks) > 3 and all(len(c.text) <= 2000 for c in loaded.chunks)
    assert len(source.head(str(root))) >= 7
    with pytest.raises(SourceError, match="not a git checkout"):
        MarkdownSource().list(str(tmp_path), project_config.load(root))
