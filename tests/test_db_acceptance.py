"""Acceptance of the word-search slice against the engine's own Postgres (skipped when it is down)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import git
from memory_engine.pipeline import evaluation
from memory_engine.pipeline.tokens import estimate_tokens
from memory_engine.settings import Settings

pytestmark = pytest.mark.db


def ask(client: Any, root: Path, query: str, **options: Any) -> dict[str, Any]:
    response = client.post("/search", json={"checkout": str(root), "query": query, **options})
    assert response.status_code == 200, response.text
    return dict(response.json())


def paths(answer: dict[str, Any]) -> list[str]:
    return [f["path"] for f in answer["fragments"]]


def test_extensions_and_all_tables(db: Any) -> None:
    extensions = {r["extname"] for r in db.fetch("SELECT extname FROM pg_extension")}
    assert {"vector", "pg_trgm"} <= extensions
    tables = {r["tablename"] for r in db.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert {
        "projects", "checkouts", "files", "checkout_files", "chunks", "identifiers", "embeddings",
        "graph_builds", "graph_nodes", "graph_edges", "symbols", "decisions", "sessions", "memory_notes",
        "query_log",
    } <= tables  # fmt: skip
    assert db.one("SELECT atttypmod AS dim FROM pg_attribute WHERE attrelid = 'embeddings'::regclass "
                  "AND attname = 'vec'")["dim"] == 1024  # fmt: skip
    assert db.migrate(Settings().sql_dir) == []  # a second start applies nothing


def test_russian_configuration_matches_word_forms(db: Any) -> None:
    row = db.one(
        "SELECT to_tsvector('russian', 'сессии') @@ to_tsquery('russian', 'сессия') AS same, "
        "       tsvector_to_array(to_tsvector('russian', 'сессии')) = "
        "       tsvector_to_array(to_tsvector('russian', 'сессия')) AS same_stem, "
        "       to_tsvector('russian', 'renewals') @@ to_tsquery('russian', 'renewal') AS english"
    )
    assert row == {"same": True, "same_stem": True, "english": True}


def test_first_search_indexes_then_nothing_is_reindexed(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    first = ask(client, root, "How long can a reader keep a borrowed book?")
    assert first["files_reindexed"] == first["files_seen"] == 8
    assert first["fragments"][0]["path"] == "docs/lending.md"
    assert first["fragments"][0]["heading_trail"] == "Lending rules > Loan period"
    assert "21 days" in first["fragments"][0]["quote"]
    assert set(first["missing"]) == {"semantic", "graph", "rerank"} and "not available: semantic" in first["text"]
    assert f"HEAD {git(root, 'rev-parse', '--short', 'HEAD')}" in first["text"]
    again = ask(client, root, "How long can a reader keep a borrowed book?")
    assert again["files_reindexed"] == 0
    assert again["fragments"] == first["fragments"]
    assert ask(client, root, "loan period", preset="fast")["missing"] == {}


def test_edit_in_second_checkout_reindexes_one_file_and_first_keeps_old_text(
    client: Any, make_checkout: Callable[..., Path], db: Any
) -> None:
    first = make_checkout("first")
    second = first.parent / "second"
    git(first, "worktree", "add", "-q", str(second), "-b", "edit")
    assert ask(client, first, "loan period")["files_reindexed"] == 8
    # identical files share chunks: the second checkout indexes nothing
    assert ask(client, second, "loan period")["files_reindexed"] == 0

    lending = second / "docs" / "lending.md"
    lending.write_text(lending.read_text().replace("for 21 days", "for 35 days as agreed by the platypus board"))
    edited = ask(client, second, "platypus board")
    assert edited["files_reindexed"] == 1
    assert edited["fragments"][0]["path"] == "docs/lending.md" and "35 days" in edited["fragments"][0]["quote"]
    assert not edited["weak"]

    old = ask(client, first, "platypus board")
    assert old["files_reindexed"] == 0
    assert "platypus" not in old["text"].replace("platypus board", "", 1)  # only the echoed question, if any
    period = ask(client, first, "How long can a reader keep a borrowed book?")
    assert "21 days" in period["fragments"][0]["quote"] and "35 days" not in period["text"]
    assert "35 days" in ask(client, second, "How long can a reader keep a borrowed book?")["text"]

    shared = db.one(
        "SELECT count(DISTINCT cf.hash) AS hashes, count(*) AS rows FROM checkout_files cf "
        "JOIN checkouts c ON c.id = cf.checkout_id WHERE c.root IN (%s, %s)", (str(first), str(second))
    )  # fmt: skip
    assert (shared["rows"], shared["hashes"]) == (16, 9)  # 8 paths each, one file differs


def test_history_is_hidden_unless_asked(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    query = "loan period 60 days before the reform"
    hidden = ask(client, root, query)
    assert not any(p.startswith("docs/archive/") or p.endswith("LOG.md") for p in paths(hidden))
    shown = ask(client, root, query, history=True)
    assert shown["fragments"][0]["path"] == "docs/archive/old-lending.md"
    assert shown["fragments"][0]["status"] == "history" and "(history)" in shown["text"]
    assert "docs/LOG.md" in paths(shown)


def test_never_and_excluded_files_are_not_indexed(client: Any, make_checkout: Callable[..., Path], db: Any) -> None:
    root = make_checkout()
    for marker in ("zebra-quartz-password", "walrus-cobalt-env", "heron-velvet-draft"):
        answer = ask(client, root, marker, history=True)
        assert answer["fragments"] == [] and "no match" in answer["text"], marker
    assert db.one("SELECT count(*) AS n FROM chunks WHERE text ~ 'zebra-quartz|walrus-cobalt|heron-velvet'")["n"] == 0


@pytest.mark.parametrize("budget", [None, 600, 300])
def test_answers_stay_within_the_token_budget(
    client: Any, make_checkout: Callable[..., Path], budget: int | None
) -> None:
    root = make_checkout()
    for query in ("reader loan book copies import catalogue branch", "сессии читателя пароль", "renew_loan"):
        answer = ask(client, root, query, history=True, **({"budget": budget} if budget else {}))
        assert answer["tokens"] == estimate_tokens(answer["text"]) <= (budget or 1500)
        assert answer["fragments"]


def test_identifier_leg_exact_typo_partial(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    for query in ("LoanScheduler", "where is LoanSchedular configured", "loansched"):
        top = ask(client, root, query, preset="fast")["fragments"][0]
        assert (top["path"], top["heading_trail"]) == ("docs/architecture.md", "Architecture > Background jobs")
        assert "exact" in top["legs"]
    assert ask(client, root, "renew_lo")["fragments"][0]["heading_trail"] == "HTTP interface > Renew a loan"


def test_path_prefix_and_weak_match(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    scoped = ask(client, root, "import_shelf command", **{"in": "docs/guides/"})
    assert scoped["fragments"] and all(p.startswith("docs/guides/") for p in paths(scoped))
    weak = ask(client, root, "Which Kubernetes ingress controller terminates TLS?")
    assert weak["weak"] and ("weak match" in weak["text"] or "no match" in weak["text"])


def test_deleted_file_disappears(client: Any, make_checkout: Callable[..., Path], db: Any) -> None:
    root = make_checkout()
    (root / "docs" / "unique.md").write_text("# Unique\n\n" + "The okapi ledger is described only here. " * 5)
    assert ask(client, root, "okapi ledger")["fragments"][0]["path"] == "docs/unique.md"
    (root / "docs" / "unique.md").unlink()
    gone = ask(client, root, "okapi ledger")
    assert "docs/unique.md" not in paths(gone)
    assert db.one("SELECT count(*) AS n FROM chunks WHERE text LIKE '%%okapi%%'")["n"] == 0


def test_token_and_origin_are_enforced(client: Any, make_checkout: Callable[..., Path]) -> None:
    body = {"checkout": str(make_checkout()), "query": "loan"}
    assert client.get("/health", headers={"Authorization": ""}).status_code == 200
    assert client.post("/search", json=body, headers={"Authorization": ""}).status_code == 401
    assert client.post("/search", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/search", json=body, headers={"Origin": "http://localhost:3000"}).status_code == 403
    assert client.get("/health", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/search", json={**body, "preset": "turbo"}).status_code == 400
    assert client.post("/search", json={**body, "checkout": "/nonexistent"}).status_code == 400


def test_status_and_query_log(client: Any, make_checkout: Callable[..., Path], db: Any) -> None:
    root = make_checkout()
    ask(client, root, "loan period")
    status = client.post("/status", json={"checkout": str(root)}).json()
    assert status["checkout"]["project"] == "fixture-library" and status["checkout"]["files"] == 8
    assert status["legs"]["available"] == ["exact", "fulltext"] and set(status["extensions"]) == {"pg_trgm", "vector"}
    row = db.one("SELECT config, leg_ms, hits, out_tokens FROM query_log ORDER BY id DESC LIMIT 1")
    assert row["config"]["preset"] == "default" and set(row["leg_ms"]) == {"fulltext", "exact"}
    assert row["hits"] > 0 and row["out_tokens"] > 0


def test_fixture_control_questions(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    questions = evaluation.parse_questions(yaml.safe_load((root / "memory-eval.yml").read_text()))
    results = []
    for q in questions:
        answer = ask(client, root, q.q)
        results.append(evaluation.Result(q, evaluation.rank_of(q, answer["fragments"], answer["weak"]),
                                         answer["tokens"], answer["total_ms"]))  # fmt: skip
    summary = evaluation.summarise(results)
    assert summary.top5 == summary.total == 8, [(r.question.q, r.rank) for r in results]
    assert summary.top1 >= 7 and summary.max_tokens <= 1500
