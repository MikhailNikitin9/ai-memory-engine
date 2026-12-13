"""Session notes against the engine's own Postgres (skipped when it is down)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git

pytestmark = pytest.mark.db

QUESTION = "where did the renewal counter go?"
TEXT = "The renewal counter moved from the loans table to the schedule table; the old column stays until June."
FAKE_TOKEN = "ghp_" + "a1B2c3D4e5" * 4


def remember(client: Any, root: Path, text: str = TEXT, **fields: Any) -> Any:
    return client.post("/notes", json={"checkout": str(root), "text": text, **fields})


def ask(client: Any, root: Path, query: str = QUESTION) -> dict[str, Any]:
    response = client.post("/search", json={"checkout": str(root), "query": query, "preset": "fast"})
    assert response.status_code == 200, response.text
    return dict(response.json())


def listed(client: Any, root: Path) -> list[dict[str, Any]]:
    response = client.get("/notes", params={"checkout": str(root)})
    assert response.status_code == 200, response.text
    return list(response.json()["notes"])


def test_a_note_is_stored_with_branch_commit_and_expiry_and_found_again(
    client: Any, db: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    before = ask(client, root)
    kept = remember(client, root, task="T-12", files=["docs/lending.md"])
    assert kept.status_code == 200, kept.text
    note = kept.json()
    assert note["branch"] == "main" and note["commit"] == git(root, "rev-parse", "HEAD")
    assert note["files"] == ["docs/lending.md"] and note["task"] == "T-12" and note["pinned"] is False
    assert 29.9 < (note["expires"] - note["created_at"]) / 86400 < 30.1
    assert note["said"].startswith(f"remembered as note {note['id']} · expires ")

    answer = ask(client, root)
    lines = answer["text"].splitlines()
    head = next(i for i, line in enumerate(lines) if "notes written by agents in earlier sessions, 1 match" in line)
    assert "not project documents" in lines[head] and head == len(lines) - 2
    assert f"branch main · {note['commit'][:9]} · task T-12 · {TEXT}" in lines[-1]
    assert "possibly outdated" not in lines[-1]
    # Beside the answer: the fragments, the weak label and the logged hit count are what they were.
    assert answer["fragments"] == before["fragments"] and answer["weak"] == before["weak"]
    assert answer["notes_found"] == 1 and before["notes_found"] == 0
    assert db.one("SELECT hits FROM query_log ORDER BY id DESC LIMIT 1")["hits"] == len(before["fragments"])
    # A question about something else does not bring the note.
    assert ask(client, root, "How long can a reader keep a borrowed book?")["notes"] == []
    # Found by the file it names and by its task, too.
    assert ask(client, root, "lending.md T-12")["notes_found"] == 1


def test_a_secret_is_refused_and_reaches_no_table(client: Any, db: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    ask(client, root)
    refused = remember(client, root, f"deploy with {FAKE_TOKEN} on staging")
    assert refused.status_code == 400
    assert "GitHub token" in refused.json()["error"] and "nothing was stored" in refused.json()["error"]
    assert FAKE_TOKEN not in refused.text and FAKE_TOKEN[-8:] not in refused.text
    assert db.one("SELECT count(*) AS n FROM memory_notes")["n"] == 0
    logged = db.one("SELECT count(*) AS n FROM query_log WHERE query_log::text LIKE %s", (f"%{FAKE_TOKEN[:12]}%",))
    assert logged["n"] == 0
    # A checkout that does not exist is not even looked at: the refusal comes first.
    assert "GitHub token" in remember(client, root / "nowhere", FAKE_TOKEN).json()["error"]


def test_over_one_kilobyte_is_refused_not_cut(client: Any, db: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    assert remember(client, root, "a" * 1024).status_code == 200
    refused = remember(client, root, "a" * 1025)
    assert refused.status_code == 400 and "1025 bytes, the limit is 1024" in refused.json()["error"]
    assert [r["n"] for r in db.fetch("SELECT octet_length(text) AS n FROM memory_notes")] == [1024]


def test_expired_notes_are_never_returned_and_go_on_the_next_write_or_status(
    client: Any, db: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    first = remember(client, root).json()["id"]
    pinned = remember(client, root, TEXT + " Pinned.", pin=True).json()
    assert pinned["pinned"] is True and pinned["expires"] is None and "never expires" in pinned["said"]
    db.execute("UPDATE memory_notes SET expires = now() - interval '1 second' WHERE id = %s", (first,))
    assert [n["id"] for n in listed(client, root)] == [pinned["id"]]
    assert [n["id"] for n in ask(client, root)["notes"]] == [pinned["id"]]
    assert db.one("SELECT count(*) AS n FROM memory_notes")["n"] == 2  # not deleted by a read

    status = client.post("/status", json={"checkout": str(root)}).json()
    assert status["checkout"]["notes"] == 1
    assert db.one("SELECT count(*) AS n FROM memory_notes")["n"] == 1

    second = remember(client, root).json()["id"]
    db.execute("UPDATE memory_notes SET expires = now() - interval '1 second' WHERE id = %s", (second,))
    remember(client, root, "another note about the schedule table")
    assert second not in {r["id"] for r in db.fetch("SELECT id FROM memory_notes")}
    # A pinned note stays whatever its age.
    db.execute("UPDATE memory_notes SET created_at = now() - interval '400 days' WHERE id = %s", (pinned["id"],))
    client.post("/status", json={})
    assert pinned["id"] in {n["id"] for n in listed(client, root)}


def test_a_changed_file_or_another_branch_marks_the_note(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    remember(client, root, files=["docs/lending.md"])
    git(root, "checkout", "-q", "-b", "feature/counter")
    (root / "docs" / "api.md").write_text("# API\n\nCounter work.\n")
    git(root, "commit", "-q", "-am", "side")
    remember(client, root, "The renewal counter is now read by the counter job.")
    git(root, "checkout", "-q", "main")
    (root / "docs" / "lending.md").write_text("# Lending rules\n\nRewritten.\n")

    lines = {line.split(" · ")[1]: line for line in ask(client, root)["text"].splitlines() if line.startswith("- ")}
    assert "possibly outdated: docs/lending.md changed since" in lines["branch main"]
    other = lines["branch feature/counter (another branch)"]
    assert "possibly outdated: its commit is not in the history of this checkout" in other


def test_at_most_three_notes_and_the_answer_says_how_many_matched(
    client: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    for n in range(5):
        remember(client, root, f"Renewal counter, finding {n}.")
    answer = ask(client, root)
    assert len(answer["notes"]) == 3 and answer["notes_found"] == 5
    assert "sessions, 5 match" in answer["text"] and "3 of them shown" in answer["text"]
    assert answer["tokens"] <= 1500


def test_list_and_delete_and_notes_stay_in_their_project(
    client: Any, make_checkout: Callable[..., Path]
) -> None:
    root, other = make_checkout("one"), make_checkout("two")
    (other / "memory.toml").write_text((other / "memory.toml").read_text().replace("fixture-library", "second"))
    a = remember(client, root, task="T-1").json()["id"]
    b = remember(client, root, "second note\nwith a second line").json()["id"]
    assert [n["id"] for n in listed(client, root)] == [b, a]
    assert listed(client, other) == [] and ask(client, other)["notes_found"] == 0

    # A note is deleted only from its own project.
    foreign = client.delete(f"/notes/{a}", params={"checkout": str(other)})
    assert foreign.status_code == 403
    assert foreign.json()["error"] == f"note {a} belongs to another project, not to second; nothing was deleted"
    assert client.delete(f"/notes/{a}").status_code == 422
    assert [n["id"] for n in listed(client, root)] == [b, a]

    assert client.delete(f"/notes/{a}", params={"checkout": str(root)}).json() == {"deleted": a}
    gone = client.delete(f"/notes/{a}", params={"checkout": str(root)})
    assert gone.status_code == 404 and gone.json()["error"] == f"no note {a}"
    assert [n["id"] for n in listed(client, root)] == [b]


def test_an_invalid_request_never_repeats_what_was_sent(
    client: Any, db: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    bodies: list[dict[str, Any]] = [
        {"checkout": str(root), "text": [FAKE_TOKEN]},
        {"text": FAKE_TOKEN},
        {"checkout": str(root), "text": "fine", "files": FAKE_TOKEN},
        {"checkout": str(root), "query": "x", "budget": FAKE_TOKEN},
    ]
    for body in bodies:
        refused = client.post("/search" if "query" in body else "/notes", json=body)
        assert refused.status_code == 422 and refused.json()["error"].startswith("invalid request: body.")
        assert FAKE_TOKEN[:12] not in refused.text and "input" not in refused.text.replace("Input should", "")
    raw = client.post("/notes", content=b'{"checkout": "x", "text": "' + FAKE_TOKEN.encode(),
                      headers={"Content-Type": "application/json"})  # fmt: skip
    assert raw.status_code == 422 and FAKE_TOKEN[:12] not in raw.text
    assert db.one("SELECT count(*) AS n FROM memory_notes")["n"] == 0


def test_text_that_is_not_text_and_a_broken_path_are_plain_refusals(
    client: Any, db: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    body = b'{"checkout": ' + json.dumps(str(root)).encode() + b', "text": "half \\ud83d of a pair"}'
    surrogate = client.post("/notes", content=body, headers={"Content-Type": "application/json"})
    assert surrogate.status_code == 400
    assert surrogate.json()["error"] == "note refused: it holds a character that is not valid text; nothing was stored"
    for response in (remember(client, Path("/tmp/a\x00b")), client.get("/notes", params={"checkout": "/tmp/a\x00b"}),
                     client.post("/search", json={"checkout": "/tmp/a\x00b", "query": "x"}),
                     client.delete("/notes/1", params={"checkout": "/tmp/a\x00b"})):  # fmt: skip
        assert response.status_code == 400 and response.json() == {"error": "checkout is not a usable path"}
    nul = client.post("/search", json={"checkout": str(root), "query": "a\x00b"})
    assert nul.status_code == 400 and nul.json() == {"error": "query is not valid text"}
    body = b'{"checkout": ' + json.dumps(str(root)).encode() + b', "query": "x", "in": "docs/\\ud83d"}'
    half = client.post("/search", content=body, headers={"Content-Type": "application/json"})
    assert half.status_code == 400 and half.json() == {"error": "in is not valid text"}
    assert db.one("SELECT count(*) AS n FROM memory_notes")["n"] == 0


def test_notes_routes_need_the_token_and_refuse_an_origin(client: Any, make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    body = {"checkout": str(root), "text": TEXT}
    assert client.post("/notes", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/notes", params={"checkout": str(root)}, headers={"Authorization": ""}).status_code == 401
    assert client.delete("/notes/1", params={"checkout": str(root)},
                         headers={"Authorization": "Bearer wrong"}).status_code == 401  # fmt: skip
    assert client.post("/notes", json=body, headers={"Origin": "http://localhost:3000"}).status_code == 403
    assert listed(client, root) == []


def test_memory_remember_is_the_same_write_and_agents_get_no_delete(
    client: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()

    def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        return dict(client.post("/mcp", json=message).json())

    done = call("memory_remember", {"checkout": str(root), "text": TEXT, "task": "T-3", "files": ["docs/api.md"]})
    assert done["result"]["isError"] is False
    assert done["result"]["content"][0]["text"].startswith("remembered as note ")
    kept = listed(client, root)
    assert [(n["text"], n["task"], n["files"], n["branch"]) for n in kept] == [(TEXT, "T-3", ["docs/api.md"], "main")]

    refused = call("memory_remember", {"checkout": str(root), "text": f"token {FAKE_TOKEN}"})
    assert refused["result"]["isError"] is True and "GitHub token" in refused["result"]["content"][0]["text"]
    assert FAKE_TOKEN not in str(refused) and len(listed(client, root)) == 1
    assert call("memory_forget", {"id": kept[0]["id"]})["error"]["message"] == "Unknown tool: memory_forget"
    found = call("memory_search", {"checkout": str(root), "query": QUESTION, "preset": "fast"})
    assert f"task T-3 · {TEXT}" in found["result"]["content"][0]["text"]
