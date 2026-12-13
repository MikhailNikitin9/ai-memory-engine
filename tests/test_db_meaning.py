"""The meaning leg against the engine's own Postgres, with a fake embedding provider (no model)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from test_db_acceptance import ask

pytestmark = pytest.mark.db

QUESTION = "prolonged extension"  # shares no word with the section it is about
ANSWER = "Lending rules > Renewals"


def indexed(client: Any, root: Path, db: Any) -> Path:
    """The first search of a new checkout embeds in the background; wait for it."""
    ask(client, root, "anything")
    client.app.state.vectors.wait(db.one("SELECT id FROM checkouts WHERE root = %s", (str(root),))["id"], 30)
    return root


def test_meaning_leg_finds_what_the_word_legs_cannot(
    meaning_client: Any, make_checkout: Callable[..., Path], embedder: Any, db: Any
) -> None:
    root = indexed(meaning_client, make_checkout(), db)
    words_only = ask(meaning_client, root, QUESTION, preset="fast")
    assert not any(f["heading_trail"] == ANSWER for f in words_only["fragments"])

    answer = ask(meaning_client, root, QUESTION, detail="full")
    top = answer["fragments"][0]
    assert (top["path"], top["heading_trail"]) == ("docs/lending.md", ANSWER)
    assert "semantic" in top["legs"] and set(answer["leg_ms"]) == {"fulltext", "exact", "semantic"}
    assert set(answer["missing"]) == {"graph", "rerank"} and "semantic" in answer["text"].splitlines()[1]
    # Nothing of the project goes to the model with the question (the fixture's memory.toml has a description).
    assert embedder.queries[-1] == QUESTION


def test_word_and_meaning_legs_agree_on_a_plain_question(
    meaning_client: Any, make_checkout: Callable[..., Path], db: Any
) -> None:
    root = indexed(meaning_client, make_checkout(), db)
    top = ask(meaning_client, root, "How long can a reader keep a borrowed book?")["fragments"][0]
    assert top["heading_trail"] == "Lending rules > Loan period" and {"fulltext", "semantic"} <= set(top["legs"])


def test_first_index_runs_in_the_background_and_says_so(
    meaning_client: Any, make_checkout: Callable[..., Path], db: Any, embedder: Any
) -> None:
    root = make_checkout()
    indexer = meaning_client.app.state.vectors
    indexer.inline_limit = 3
    first = ask(meaning_client, root, "How long can a reader keep a borrowed book?")
    assert first["missing"]["semantic"].startswith("still indexing 8 files")
    assert "not available: " in first["text"] and first["fragments"]  # the word legs answered meanwhile
    checkout = db.one("SELECT id FROM checkouts WHERE root = %s", (str(root),))["id"]
    indexer.wait(checkout, 30)
    status = meaning_client.post("/status", json={"checkout": str(root)}).json()
    assert status["checkout"]["sections_without_vector"] == 0 and status["checkout"]["sections"] == status["vectors"]
    done = ask(meaning_client, root, QUESTION)
    assert "semantic" not in done["missing"] and done["fragments"][0]["heading_trail"] == ANSWER

    # An edit adds a few sections: they get their vectors before the answer, and nothing else is embedded again.
    before = embedder.documents
    lending = root / "docs" / "lending.md"
    lending.write_text(lending.read_text() + "\n## Penalties abroad\n\n" + "Overdue items cost a fine overseas. " * 6)
    edited = ask(meaning_client, root, "penalty for an overdue item overseas")
    assert edited["files_reindexed"] == 1 and "semantic" not in edited["missing"]
    assert edited["fragments"][0]["heading_trail"] == "Lending rules > Penalties abroad"
    assert 0 < embedder.documents - before <= 3


def test_model_that_cannot_run_leaves_the_word_legs_and_a_notice(
    meaning_client: Any, make_checkout: Callable[..., Path], embedder: Any
) -> None:
    embedder.broken = "the model server did not start"
    answer = ask(meaning_client, make_checkout(), "How long can a reader keep a borrowed book?")
    assert answer["fragments"][0]["heading_trail"] == "Lending rules > Loan period"
    assert answer["missing"]["semantic"] == "the model server did not start"
    assert "not available: " in answer["text"] and "semantic (the model server did not start)" in answer["text"]
    assert set(answer["leg_ms"]) == {"fulltext", "exact"}


def test_model_not_installed_is_said_in_answer_and_status(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    answer = ask(client, root, "How long can a reader keep a borrowed book?")
    assert answer["missing"]["semantic"] == "no embedding model installed; run `mem setup`"
    assert answer["fragments"][0]["heading_trail"] == "Lending rules > Loan period"
    status = client.post("/status", json={"checkout": str(root)}).json()
    assert status["embedding"]["installed"] is False and "semantic" in status["legs"]["not_available"]
    assert ask(client, root, "loan period", preset="fast")["missing"] == {}  # the fast preset asks for no model


def test_history_stays_hidden_from_the_meaning_leg(
    meaning_client: Any, make_checkout: Callable[..., Path], db: Any
) -> None:
    root = indexed(meaning_client, make_checkout(), db)
    hidden = ask(meaning_client, root, "loan period 60 days before the reform")
    assert not any(f["path"].startswith("docs/archive/") for f in hidden["fragments"])
    shown = ask(meaning_client, root, "loan period 60 days before the reform", history=True)
    assert any(f["path"].startswith("docs/archive/") and "semantic" in f["legs"] for f in shown["fragments"])
