"""Usage statistics without a database: the text, the anonymous report, the share link, who asks."""

from __future__ import annotations

import io
import json
import stat
import time
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from memory_engine.api import mcp
from memory_engine.cli import main as cli
from memory_engine.cli import mcp_stdio
from memory_engine.domain.models import Usage
from memory_engine.pipeline import stats
from memory_engine.pipeline.tokens import estimate_tokens

FORBIDDEN = ("saved", "saving", "economy", "reduction")
TYPICAL = Usage(queries=24, first=1_700_000_000.0, last=1_700_003_600.0, tokens=12450, tokens_median=520.0,
                ms_median=1800.0, match={"sure": 15, "meaning": 5, "weak": 2, "none": 2},
                presets={"default": 18, "fast": 6}, reranked=18, sessions=3,
                clients={"claude-code": 20, "cli": 4})  # fmt: skip


def as_row(usage: Usage, **extra: Any) -> dict[str, Any]:
    return {**usage.__dict__, **extra}


def test_a_typical_answer_is_short_and_says_what_was_counted() -> None:
    text = stats.render(TYPICAL, "project fixture-library", "week")
    lines = text.splitlines()
    assert lines[0] == "# memory engine · project fixture-library · last 7 days"
    assert lines[1] == "queries 24 · 3 sessions · tokens returned 12 450 (median 520) · answer time median 1.8 s"
    assert lines[2] == "match: sure 15 · by meaning 5 · weak 2 · nothing found 2"
    assert lines[3] == "modes: default 18 · fast 6 · second model ran 18 times"
    assert lines[4] == stats.WHY and len(lines) == 5
    assert estimate_tokens(text) <= 120


def test_session_scope_names_its_start_and_not_a_session_count() -> None:
    text = stats.render(TYPICAL, "", "all", session=True)
    start = time.strftime("%H:%M", time.localtime(TYPICAL.first))
    assert text.splitlines()[0] == f"# memory engine · this session (since {start})"
    assert "sessions" not in text
    assert estimate_tokens(text) <= 120


def test_no_queries_is_one_line() -> None:
    text = stats.render(Usage(), "all projects", "today")
    assert text == "# memory engine · all projects · today: no queries recorded"


def test_earlier_rows_are_counted_apart() -> None:
    mixed = Usage(queries=5, earlier=13561, tokens=3500, tokens_median=700.0, ms_median=4800.0,
                  presets={"default": 5}, match={"sure": 4, "meaning": 1}, reranked=5, sessions=1)  # fmt: skip
    lines = stats.render(mixed, "project x", "all").splitlines()
    assert lines[1] == "queries 5 · 1 session · tokens returned 3 500 (median 700) · answer time median 4.8 s"
    assert lines[4] == "earlier, before v0.2.0: 13 561 queries, not counted above (mostly control runs)"
    only_old = stats.render(Usage(earlier=4), "project x", "all").splitlines()
    assert only_old == ["# memory engine · project x · all time: no queries recorded", lines[4].replace("13 561", "4")]
    assert "earlier" not in stats.render(mixed, "project x", "all", session=True)


def test_no_gain_is_claimed_anywhere_but_the_last_line() -> None:
    report = stats.anonymous([as_row(TYPICAL)], "all", "0.1.0", "Linux", "x86_64")
    shared, link = stats.share(report, "https://example.org/engine")
    texts = [
        *stats.render(TYPICAL, "project x", "all").splitlines()[:-1],
        *stats.render(TYPICAL, "project x", "today", session=True).splitlines()[:-1],
        stats.render(Usage(), "project x", "all"),
        mcp.STATS["description"],
        json.dumps(mcp.STATS["schema"]),
        shared,
        urllib.parse.unquote(link or ""),
        json.dumps(report),
        cli._parser().format_help(),
    ]
    for text in texts:
        for word in FORBIDDEN:
            assert word not in text.lower(), f"{word!r} in {text!r}"
    assert "saved is not measured" in stats.WHY


def test_the_tool_description_is_short() -> None:
    assert len(mcp.STATS["description"]) <= 250


@pytest.mark.parametrize("value", ["claude-code", "Claude Code 2.1", "a" * 64, "9f3c_x.y"])
def test_a_plain_label_is_kept(value: str) -> None:
    assert stats.label(value) == value


@pytest.mark.parametrize("value", ["", " ", "a" * 65, "a/b", "a\nb", "имя", "x;y", None, 7, ["a"]])
def test_anything_else_is_ignored(value: object) -> None:
    assert stats.label(value) is None


def test_periods_start_where_they_say() -> None:
    now = time.mktime((2026, 3, 10, 15, 30, 0, 0, 0, -1))
    assert stats.since("all", now) is None
    assert stats.since("week", now) == now - 7 * 86400
    assert stats.since("month", now) == now - 30 * 86400
    assert time.localtime(stats.since("today", now))[:6] == (2026, 3, 10, 0, 0, 0)


def test_the_anonymous_report_carries_only_counts() -> None:
    rows = [as_row(TYPICAL, name="walrus-crm", root="/srv/walrus", session="s-123"), as_row(Usage(queries=1))]
    report = stats.anonymous(rows, "week", "0.1.0", "Linux", "x86_64")
    assert [p["project"] for p in report["projects"]] == ["project-1", "project-2"]
    assert report["engine"] == "0.1.0" and report["platform"] == {"system": "Linux", "machine": "x86_64"}
    assert report["projects"][0]["clients"] == {"claude-code": 20, "cli": 4}
    assert set(report["projects"][0]) == {"project", "queries", "earlier", "first", "last", "tokens", "tokens_median",
                                          "answer_ms_median", "match", "presets", "reranked", "sessions",
                                          "clients"}  # fmt: skip
    dumped = json.dumps(report)
    assert "walrus" not in dumped and "s-123" not in dumped


def test_the_share_link_carries_the_text_and_stays_short() -> None:
    report = stats.anonymous([as_row(TYPICAL)], "all", "0.1.0", "Linux", "x86_64")
    text, link = stats.share(report, "https://example.org/engine")
    assert text.splitlines()[0] == "memory engine 0.1.0 on Linux x86_64, all time"
    assert text.splitlines()[1].startswith("project-1: 24 queries, 3 sessions, 12 450 tokens returned")
    assert link is not None and link.startswith("https://t.me/share/url?url=https%3A%2F%2Fexample.org%2Fengine&text=")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
    assert query == {"url": ["https://example.org/engine"], "text": [text]}

    many = stats.anonymous([as_row(TYPICAL)] * 30, "all", "0.1.0", "Linux", "x86_64")
    text, link = stats.share(many, "https://example.org/engine")
    assert link is not None and len(link) < 2000
    shown = [line for line in text.splitlines() if line.startswith("project-")]
    assert 0 < len(shown) < 30 and text.splitlines()[-1] == f"and {30 - len(shown)} more projects"
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)["text"] == [text]

    assert stats.share(report, None) == (text.splitlines()[0] + "\n" + shown[0], None)
    assert stats.share(stats.anonymous([], "all", "0.1.0", "Linux", "x86_64"), None)[0].endswith("no queries recorded")


# --- who asks -----------------------------------------------------------------------------------------


class FakeClient:
    """Stands in for the HTTP client: keeps what was sent and answers from a table."""

    def __init__(self, replies: dict[str, Any] | None = None) -> None:
        self.headers: dict[str, str] = {}
        self.sent: list[tuple[str, dict[str, Any] | None, dict[str, str]]] = []
        self.replies = replies or {}

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        self.sent.append((path, body, dict(self.headers)))
        return dict(self.replies.get(path, {"jsonrpc": "2.0", "id": (body or {}).get("id"), "result": {}}))


def shim(*messages: dict[str, Any]) -> FakeClient:
    client = FakeClient()
    lines = b"\n".join(json.dumps(m).encode() for m in messages) + b"\n"
    mcp_stdio.serve(client, io.BytesIO(lines), io.BytesIO())  # type: ignore[arg-type]
    return client


def test_the_shim_sends_one_session_id_and_the_client_name_with_every_request() -> None:
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "claude-code"}}}
    client = shim(hello, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                  {"jsonrpc": "2.0", "id": 3, "method": "ping"})  # fmt: skip
    sessions = {headers["X-Memory-Session"] for _, _, headers in client.sent}
    assert len(client.sent) == 3 and len(sessions) == 1
    assert stats.label(sessions.pop()) is not None
    assert [headers.get("X-Memory-Client") for _, _, headers in client.sent] == ["claude-code"] * 3
    assert shim(hello).sent[0][2]["X-Memory-Session"] != client.sent[0][2]["X-Memory-Session"]


@pytest.mark.parametrize("params", [None, {}, {"clientInfo": "x"}, {"clientInfo": {"name": "bad\r\nX-Evil: 1"}},
                                    {"clientInfo": {"name": "x" * 65}}, {"clientInfo": {"name": 5}}])  # fmt: skip
def test_a_client_name_that_is_not_a_label_is_not_sent(params: Any) -> None:
    hello: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    if params is not None:
        hello["params"] = params
    assert "X-Memory-Client" not in shim(hello).sent[0][2]


class Who(BaseModel):
    text: str = ""
    session: Any = None
    client: Any = None


def test_identity_reaches_the_tool_and_the_model_cannot_set_it() -> None:
    tools = {"who": mcp.Tool("who", "says who asks", {"type": "object"}, Who,
                             lambda req: f"{req.session}/{req.client}/{req.text}")}  # fmt: skip
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "who", "arguments": {"text": "t", "session": "forged"}}}  # fmt: skip
    said = mcp.handle(call, tools, str, {"session": "s-1", "client": None})
    assert said is not None and said["result"]["content"][0]["text"] == "s-1/None/t"
    absent = mcp.handle(call, tools, str, {"session": None, "client": None})
    assert absent is not None and absent["result"]["content"][0]["text"] == "None/None/t"


# --- the command --------------------------------------------------------------------------------------

FOUND = {"scope": "project", "period": "all", "project": "walrus-crm", "text": "the text",
         "usage": as_row(TYPICAL), "projects": [as_row(TYPICAL, name="walrus-crm")]}  # fmt: skip


def run_stats(monkeypatch: pytest.MonkeyPatch, *argv: str) -> FakeClient:
    client = FakeClient({"/stats": FOUND})
    monkeypatch.setattr(cli, "Client", lambda: client)
    assert cli.main(["stats", *argv]) == 0
    return client


def test_stats_asks_for_the_project_of_the_checkout_or_for_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "memory.toml").write_text('[project]\nname = "x"\n')
    client = run_stats(monkeypatch, "--checkout", str(tmp_path), "--week")
    assert client.sent[0][:2] == ("/stats", {"scope": "project", "period": "week", "checkout": str(tmp_path.resolve())})
    assert capsys.readouterr().out == "the text\n"
    client = run_stats(monkeypatch, "--all")
    assert client.sent[0][1] == {"scope": "all", "period": "all", "checkout": None}
    with pytest.raises(SystemExit):
        cli.main(["stats", "--all", "--week", "--today"])


def test_export_is_anonymous_and_private_and_share_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "report.json"
    target.write_text("old")
    target.chmod(0o644)
    monkeypatch.setattr(cli, "_repository", lambda: "https://example.org/engine")
    run_stats(monkeypatch, "--all", "--export", str(target), "--share")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    report = json.loads(target.read_text())
    assert report["projects"][0]["project"] == "project-1" and report["projects"][0]["queries"] == 24
    out = capsys.readouterr().out
    assert "walrus" not in target.read_text() + out
    lines = out.splitlines()
    assert lines[-2] == "nothing is sent until you open the link and press send:"
    assert lines[-1].startswith("https://t.me/share/url?url=https%3A%2F%2Fexample.org%2Fengine&text=memory%20engine")

    monkeypatch.setattr(cli, "_repository", lambda: None)
    run_stats(monkeypatch, "--all", "--share")
    out = capsys.readouterr().out
    assert "project-1: 24 queries" in out and "t.me" not in out


def test_the_repository_comes_from_the_package_metadata() -> None:
    url = cli._repository()
    assert url is not None and url.startswith("https://")


def test_a_fast_answer_time_is_shown_in_milliseconds() -> None:
    from memory_engine.pipeline.stats import _seconds

    assert _seconds(1840.0) == "1.8 s" and _seconds(50.4) == "50 ms" and _seconds(0.2) == "1 ms"


def test_a_shared_report_names_only_known_clients() -> None:
    from memory_engine.pipeline.stats import _shared_clients

    assert _shared_clients({"claude-code": 2, "cli": 1, "acme-billing-bot": 3, "jane": 1}) == {
        "claude-code": 2, "cli": 1, "other": 4}  # fmt: skip


def test_a_client_cannot_take_the_name_of_control_runs() -> None:
    from memory_engine.cli.mcp_stdio import _client_name

    assert _client_name({"params": {"clientInfo": {"name": "eval"}}}) is None
    assert _client_name({"params": {"clientInfo": {"name": "claude-code"}}}) == "claude-code"
