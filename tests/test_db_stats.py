"""Usage statistics against the engine's own Postgres (skipped when it is down)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from memory_engine.cli import main as cli

pytestmark = pytest.mark.db

NAME = "walrus-cobalt-crm"
FOLDER = "quokka-vermilion-folder"
SESSION = "sess-8f1c2d3e4b5a6978"
OTHER = "sess-other-0000"


def ask(http: Any, root: Path, query: str = "How long can a reader keep a borrowed book?", **fields: Any) -> Any:
    response = http.post("/search", json={"checkout": str(root), "query": query, "preset": "fast", **fields})
    assert response.status_code == 200, response.text
    return response.json()


def stats(client: Any, **body: Any) -> dict[str, Any]:
    response = client.post("/stats", json=body)
    assert response.status_code == 200, response.text
    return dict(response.json())


def call_tool(client: Any, name: str, arguments: dict[str, Any], **headers: str) -> dict[str, Any]:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    response = client.post("/mcp", json=message, headers=headers)
    assert response.status_code == 200, response.text
    return dict(response.json()["result"])


def named(make_checkout: Callable[..., Path], folder: str, name: str) -> Path:
    root = make_checkout(folder)
    config = root / "memory.toml"
    config.write_text(config.read_text().replace("fixture-library", name))
    return root


def test_a_query_is_logged_with_its_match_time_session_and_client(
    client: Any, db: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    answer = ask(client, root, session=SESSION, client="claude-code")
    ask(client, root, "zzqx vvkw nothing like it", session="bad/id", client="x" * 65)
    rows = db.fetch("SELECT match, total_ms, rerank_ms, session, client FROM query_log ORDER BY id")
    assert rows[0]["match"] == answer["match"] and rows[0]["total_ms"] > 0
    assert rows[0]["rerank_ms"] is None  # preset fast: the reranker did not run
    assert (rows[0]["session"], rows[0]["client"]) == (SESSION, "claude-code")
    # Not a label: ignored, and the search still answered.
    assert (rows[1]["session"], rows[1]["client"]) == (None, None)
    assert rows[1]["match"] in ("none", "weak")


def test_the_aggregate_counts_by_project_session_and_period_and_leaves_eval_out(
    client: Any, db: Any, make_checkout: Callable[..., Path]
) -> None:
    root, second = make_checkout(), named(make_checkout, "two", "second")
    first = ask(client, root, session=SESSION, client="claude-code")
    ask(client, root, "zzqx vvkw nothing like it", session=SESSION, client="claude-code")
    ask(client, root, session=OTHER, client="cli")
    ask(client, root, client="eval")
    ask(client, second, client="cli")
    # A row from before the new columns, a year old.
    db.execute(
        "INSERT INTO query_log (project_id, config, leg_ms, hits, out_tokens, at) "
        "SELECT id, '{\"preset\": \"default\"}', '{}', 3, 1000, now() - interval '400 days' "
        "FROM projects WHERE name = 'fixture-library'"
    )

    project = stats(client, checkout=str(root), scope="project", period="all")
    usage = project["usage"]
    assert project["project"] == "fixture-library" and usage["queries"] == 3 and usage["earlier"] == 1
    assert "not recorded" not in usage["match"] and sum(usage["match"].values()) == 3
    assert usage["presets"] == {"fast": 3}
    assert usage["clients"] == {"claude-code": 2, "cli": 1}
    assert usage["sessions"] == 2 and usage["reranked"] == 0
    assert usage["first"] < usage["last"] and usage["ms_median"] > 0
    assert usage["tokens"] >= first["tokens"]
    assert "earlier, before v0.2.0: 1 query, not counted above" in project["text"]
    assert project["text"].splitlines()[0] == "# memory engine · project fixture-library · all time"

    week = stats(client, checkout=str(root), scope="project", period="week")
    assert week["usage"]["queries"] == 3 and "not recorded" not in week["usage"]["match"]
    assert stats(client, checkout=str(root), scope="project", period="today")["usage"]["queries"] == 3

    session = stats(client, scope="session", session=SESSION)
    assert session["usage"]["queries"] == 2 and session["usage"]["clients"] == {"claude-code": 2}
    assert session["text"].splitlines()[0].startswith("# memory engine · this session (since ")
    assert stats(client, session=SESSION)["scope"] == "session"  # the default when a session is named
    assert stats(client, checkout=str(second), scope="session", session=SESSION)["usage"]["queries"] == 0

    everything = stats(client, scope="all")
    assert everything["usage"]["queries"] == 4 and everything["usage"]["earlier"] == 1
    assert [(p["name"], p["queries"]) for p in everything["projects"]] == [("fixture-library", 3), ("second", 1)]
    assert everything["text"].splitlines()[0] == "# memory engine · all projects · all time"


def test_nothing_asked_yet_and_requests_that_cannot_be_answered(
    client: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    empty = stats(client, checkout=str(root))
    assert empty["scope"] == "project" and empty["usage"]["queries"] == 0 and empty["projects"] == []
    assert empty["text"] == "# memory engine · project fixture-library · all time: no queries recorded"
    assert client.post("/stats", json={"scope": "session"}).status_code == 400
    assert client.post("/stats", json={"scope": "session", "session": "not/a/label"}).status_code == 400
    assert client.post("/stats", json={"scope": "project"}).status_code == 400
    assert client.post("/stats", json={"scope": "all", "period": "year"}).status_code == 422
    assert client.post("/stats", json={"scope": "all"}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/stats", json={"scope": "all"}, headers={"Origin": "http://localhost"}).status_code == 403


def test_memory_stats_counts_the_session_of_the_request_headers(
    client: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    mine = {"X-Memory-Session": SESSION, "X-Memory-Client": "claude-code"}
    for query in ("How long can a reader keep a borrowed book?", "LoanScheduler"):
        found = call_tool(client, "memory_search", {"checkout": str(root), "query": query, "preset": "fast"}, **mine)
        assert found["isError"] is False
    call_tool(client, "memory_search", {"checkout": str(root), "query": "late returns", "preset": "fast"},
              **{"X-Memory-Session": OTHER})  # fmt: skip
    ask(client, root)

    text = call_tool(client, "memory_stats", {}, **mine)["content"][0]["text"]
    assert text.splitlines()[0].startswith("# memory engine · this session (since ")
    assert text.splitlines()[1].startswith("queries 2 · tokens returned ")
    assert SESSION not in text and OTHER not in text
    # A session named in the arguments is not the caller's: the headers decide.
    forged = call_tool(client, "memory_stats", {"session": OTHER}, **mine)["content"][0]["text"]
    assert forged.splitlines()[1].startswith("queries 2 ")
    project = call_tool(client, "memory_stats", {"checkout": str(root), "scope": "project"}, **mine)
    assert project["content"][0]["text"].splitlines()[1].startswith("queries 4 · 2 sessions")
    # No session in the request: the project of the checkout, and without one a plain refusal.
    assert "queries 4" in call_tool(client, "memory_stats", {"checkout": str(root)})["content"][0]["text"]
    refused = call_tool(client, "memory_stats", {})
    assert refused["isError"] is True and "checkout" in refused["content"][0]["text"]


class OverHttp:
    """The CLI's client, talking to the test service."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        response = self.client.request(method, path, json=body)
        assert response.status_code == 200, response.text
        return dict(response.json())


def test_the_export_names_no_project_path_or_session(
    client: Any, db: Any, make_checkout: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    root = named(make_checkout, FOLDER, NAME)
    ask(client, root, session=SESSION, client="claude-code")
    ask(client, root, "LoanScheduler", session=SESSION, client="claude-code")
    ask(client, make_checkout("plain"), client="cli")
    assert db.one("SELECT count(*) AS n FROM query_log WHERE session = %s", (SESSION,))["n"] == 2
    assert db.one("SELECT count(*) AS n FROM checkouts WHERE root LIKE %s", (f"%{FOLDER}%",))["n"] == 1

    monkeypatch.setattr(cli, "Client", lambda: OverHttp(client))
    target = tmp_path / "report.json"
    assert cli.main(["stats", "--all", "--export", str(target), "--share"]) == 0
    exported = target.read_bytes()
    report = json.loads(exported)
    assert [(p["project"], p["queries"]) for p in report["projects"]] == [("project-1", 2), ("project-2", 1)]
    assert report["projects"][0]["clients"] == {"claude-code": 2}
    printed = capsys.readouterr().out.replace(str(target), "")
    for secret in (NAME, FOLDER, SESSION, "fixture-library", str(tmp_path), tmp_path.name, "sess-"):
        assert secret.encode() not in exported, secret
        assert secret not in printed, secret
