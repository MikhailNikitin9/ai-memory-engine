"""Session notes without a database: the secret scan, the refusals, the block in the answer, git freshness."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import git
from memory_engine.adapters.git import NOT_IN_HISTORY, UNKNOWN_COMMIT, GitRepository
from memory_engine.domain.config import preset, with_options
from memory_engine.domain.models import Answer, Checkout, FusedHit, Hit, Note, Scope, SyncReport
from memory_engine.errors import NoteRefused
from memory_engine.pipeline import context, notes, secrets
from memory_engine.pipeline.search import search

DAY = time.strftime("%Y-%m-%d", time.localtime(1_800_000_000.0))
CHECKOUT = Checkout(1, 1, "fixture-library", "/nowhere", "abc1234")

# Random-looking, but fixed: 48 bytes of a hash chain, in base64.
RANDOM = base64.b64encode(hashlib.sha256(b"a").digest() + hashlib.sha256(b"b").digest()[:16]).decode()

# Fake secrets, put together here so that no scanner finds one in the repository.
FAKES = {
    "private key block": "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEvQIBADANBgkq\n-----END RSA " + "PRIVATE KEY-----",
    "AWS access key": "AKIA" + "IOSFODNN7" + "EXAMPLE",
    "GitHub token": "ghp_" + "a1B2c3D4e5" * 4,
    "Slack token": "xoxb-" + "123456789012-" + "abcdefghijkl",
    "Stripe key": "sk_" + "live_" + "a1b2c3d4e5f6g7h8i9j0",
    "Google API key": "AIza" + "Sy" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q",
    "JSON web token": "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0" + ".c2lnbmF0dXJl",
    "bearer token": "Authorization: Bearer " + "abcdef0123456789abcdef",
    "URL with credentials": "postgres://admin:" + "hunter2" + "@db.example.test:5432/app",
    "password or token assignment": "DB_PASSWORD=" + "hunter2",
    "long random string": RANDOM,
}


class FakeStore:
    def __init__(self, found: Sequence[Note] = ()) -> None:
        self.found, self.added, self.purged = list(found), [], 0  # type: ignore[var-annotated]

    def purge(self) -> int:
        self.purged += 1
        return 0

    def add(self, checkout: Checkout, text: str, task: str, branch: str, commit: str,
            files: Sequence[str], days: float | None) -> Note:  # fmt: skip
        self.added.append((text, task, branch, commit, tuple(files), days))
        return Note(len(self.added), text, task, branch, commit, tuple(files), days is None, 0.0, None)

    def match(self, checkout: Checkout, query: str, min_match: float) -> list[Note]:
        return list(self.found)


class FakeRepository:
    def __init__(self, branch: str = "main", outdated: str = "") -> None:
        self._branch, self._outdated = branch, outdated

    def branch(self, root: str) -> str:
        return self._branch

    def commit(self, root: str) -> str:
        return "c" * 40

    def outdated(self, root: str, commit: str, files: Sequence[str]) -> str:
        return self._outdated


def note(n: int, text: str = "the loan period moved to settings", **fields: object) -> Note:
    base = Note(n, text, "T-1", "main", "abcdef0123456789", ("docs/lending.md",), False, 1_800_000_000.0, None)
    return replace(base, **fields)  # type: ignore[arg-type]


def hit(n: int, text: str = "text") -> Hit:
    return Hit(chunk_id=n, path="a.md", line_start=n, line_end=n + 5, heading_trail=f"Doc > S{n}", text=text,
               status="current", leg="fulltext", score=1.0, match=1.0)  # fmt: skip


# --- secret scan --------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(FAKES))
def test_scan_names_the_kind_of_secret(kind: str) -> None:
    assert secrets.scan(f"deploy notes: {FAKES[kind]} was used on staging") == kind


@pytest.mark.parametrize("text", [
    "token: \"" + "s3cr3t-value" + "\"", "api_key = '" + "k9k9k9k9" + "'", '{"client_secret": "' + "zz11yy22" + '"}',
    "password: " + "hunter2", "ACCESS-KEY=" + "abc", "passwd = " + "qwerty",
])  # fmt: skip
def test_scan_finds_assignments_with_a_value(text: str) -> None:
    assert secrets.scan(text) == "password or token assignment"


@pytest.mark.parametrize("text", [
    "The loan period is read from LENDING_MAX_DAYS; renewals are refused once the book is overdue.",
    "token: kept in the config folder, mode 600",
    "set PASSWORD=<password> and TOKEN=${TOKEN} before the run; password=*** in the log",
    "the token is required; Bearer header is checked in the guard middleware",
    "fixed in commit 3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39, see src/library/adapters/postgres/retrievers.py",
    "sha256 " + hashlib.sha256(b"x").hexdigest(),
    "see https://example.test/docs/page?id=12 and ssh://git@example.test/repo.git",
    "Срок выдачи книги — 21 день; пароль хранится в файле настроек.",
    "LoanSchedulerConfigurationFactoryBuilderRegistry and renew_loan_after_the_due_date_v2 are the places",
])  # fmt: skip
def test_scan_lets_ordinary_notes_through(text: str) -> None:
    assert secrets.scan(text) is None


# --- refusals -----------------------------------------------------------------------------------------


def test_size_rule_counts_bytes_and_says_so() -> None:
    notes.check("a" * 1024, "", [])
    notes.check("я" * 512, "", [])
    with pytest.raises(NoteRefused, match="1025 bytes, the limit is 1024"):
        notes.check("a" * 1025, "", [])
    with pytest.raises(NoteRefused, match="1026 bytes"):
        notes.check("я" * 513, "", [])
    with pytest.raises(NoteRefused, match="empty"):
        notes.check("  \n", "", [])


@pytest.mark.parametrize("files", [["/etc/passwd"], ["../other/a.py"], ["a.py"] * 21, ["x" * 301]])
def test_files_must_be_short_relative_paths(files: list[str]) -> None:
    with pytest.raises(NoteRefused):
        notes.check("fine", "", files)


@pytest.mark.parametrize("kind", sorted(FAKES))
def test_a_secret_is_refused_unechoed_and_nothing_is_stored(kind: str) -> None:
    store = FakeStore()
    for fields in ({"text": f"used {FAKES[kind]} here"}, {"text": "fine", "task": FAKES[kind][:200]}):
        if "\n" in fields.get("task", ""):
            continue
        with pytest.raises(NoteRefused) as refused:
            notes.remember(store, FakeRepository(), CHECKOUT, days=30, **fields)
        assert kind in str(refused.value) and "nothing was stored" in str(refused.value)
        assert FAKES[kind] not in str(refused.value) and FAKES[kind][-8:] not in str(refused.value)
    assert store.added == [] and store.purged == 0


def test_remember_stores_branch_commit_files_and_lifetime() -> None:
    store = FakeStore()
    kept = notes.remember(store, FakeRepository("feature/x"), CHECKOUT, "  renewals moved  ", " T-7 ",
                          ["docs/lending.md", " "], days=30)  # fmt: skip
    assert store.added == [("renewals moved", "T-7", "feature/x", "c" * 40, ("docs/lending.md",), 30)]
    assert store.purged == 1 and kept.pinned is False
    notes.remember(store, FakeRepository(), CHECKOUT, "kept for good", pin=True, days=30)
    assert store.added[-1][-1] is None


# --- recall and the block in the answer ---------------------------------------------------------------


def test_recall_caps_the_notes_and_marks_branch_and_freshness() -> None:
    found = [note(n, branch="main" if n % 2 else "feature/x") for n in range(1, 6)]
    shown, total = notes.recall(FakeStore(found), FakeRepository("main", "docs/lending.md changed since"),
                                "loan period", CHECKOUT, preset("fast"))  # fmt: skip
    assert total == 5 and [n.id for n in shown] == [1, 2, 3]
    assert [n.other_branch for n in shown] == [False, True, False]
    assert all(n.outdated == "docs/lending.md changed since" for n in shown)
    assert notes.recall(FakeStore(), FakeRepository(), "loan period", CHECKOUT, preset("fast")) == ([], 0)


def run(found: Sequence[Note], hits: Sequence[Hit], **options: int) -> Answer:
    class Leg:
        name = "fulltext"

        def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
            return list(hits)

    config = with_options(preset("fast"), **options)  # type: ignore[arg-type]
    return search("loan period settings", Scope(CHECKOUT), config, {"fulltext": Leg()}, {},
                  SyncReport(1, 0, 0, 0.0), note_store=FakeStore(found), repository=FakeRepository())  # fmt: skip


def test_notes_follow_the_fragments_and_are_no_hit() -> None:
    answer = run([note(1), note(2, branch="feature/x", task="", outdated="x")], [hit(1), hit(2)])
    lines = answer.text.splitlines()
    head = next(i for i, line in enumerate(lines) if "notes written by agents" in line)
    assert "not project documents" in lines[head] and ", 2 match" in lines[head]
    assert all(not line.startswith("- ") for line in lines[:head]) and len(lines) == head + 3
    assert lines[head + 1] == f"- {DAY} · branch main · abcdef012 · task T-1 · the loan period moved to settings"
    assert lines[head + 2].startswith(f"- {DAY} · branch feature/x (another branch) · abcdef012 · the loan")
    assert [f.path for f in answer.fragments] == ["a.md", "a.md"] and answer.notes_found == 2

    # A question only a note matches is still a question the documents do not answer.
    alone = run([note(1)], [])
    assert "# no match in this checkout" in alone.text and f"- {DAY} · branch main" in alone.text
    assert alone.fragments == [] and alone.weak is True
    assert run([], [hit(1)]).text == run([], [hit(1)]).text and "notes written" not in run([], [hit(1)]).text


def test_a_possibly_outdated_note_says_so() -> None:
    config = preset("fast")
    answer = Answer("p", "/c", "abc", "q", "fast", 0, 1, 0.0, {}, {}, False)
    answer.notes, answer.notes_found = [note(1, outdated=NOT_IN_HISTORY, other_branch=True)], 4
    context.build(answer, [FusedHit(hit(1), 1.0, ("fulltext",))], config)
    assert "sessions, 4 match" in answer.text and ", 1 of them shown" in answer.text
    assert f"possibly outdated: {NOT_IN_HISTORY} · the loan period" in answer.text


def quotes(answer: Answer) -> list[int]:
    return [len(f.quote) for f in answer.fragments]


@pytest.mark.parametrize("budget", [1500, 600, 300])
def test_notes_take_only_what_the_answer_leaves(budget: int) -> None:
    long = "the loan period moved to settings " + "word " * 180
    hits = [hit(n, "A reader can keep a borrowed book for 21 days. " * 12) for n in range(1, 11)]
    plain = run([], hits, token_budget=budget)
    for found in ([note(n, long) for n in (1, 2, 3)], [note(1)], [note(1, long)]):
        answer = run(found, hits, token_budget=budget)
        assert answer.tokens <= budget and answer.notes_found == len(found)
        # Never a fragment fewer than without notes.
        assert [f.line_start for f in answer.fragments] == [f.line_start for f in plain.fragments]
        if answer.notes:
            assert all(got <= had for got, had in zip(quotes(answer), quotes(plain), strict=True))
            if len(answer.notes) < len(found):
                assert f"{len(found)} match" in answer.text and f", {len(answer.notes)} of them shown" in answer.text
        else:
            # No note fits: the answer without notes, and at most one line more.
            assert quotes(answer) == quotes(plain)
            extra = answer.text.removeprefix(plain.text)
            line = (f"\n# notes written by agents in earlier sessions, {len(found)} match — not project documents, "
                    "not ranked; check them against the code, none shown (token budget)")  # fmt: skip
            assert extra in ("", line)


def test_what_the_notes_cost_at_each_budget() -> None:
    long = "the loan period moved to settings " + "word " * 180
    hits = [hit(n, "A reader can keep a borrowed book for 21 days. " * 12) for n in range(1, 11)]
    three = [note(n, long) for n in (1, 2, 3)]
    shown = {b: len(run(three, hits, token_budget=b).notes) for b in (1500, 600, 300)}
    assert shown[1500] >= 1 and shown[300] == 0 and shown[1500] >= shown[600]
    # A short note costs the quotes a little, not the fragments.
    short, plain = run([note(1)], hits, token_budget=600), run([], hits, token_budget=600)
    assert len(short.notes) == 1 and len(short.fragments) == len(plain.fragments) and sum(quotes(short)) > 0
    # With room to spare nothing shrinks at all.
    roomy, alone = run([note(1)], hits[:2]), run([], hits[:2])
    assert quotes(roomy) == quotes(alone) and len(roomy.notes) == 1


# --- git ----------------------------------------------------------------------------------------------


def test_git_says_when_a_note_may_be_outdated(make_checkout: Callable[..., Path]) -> None:
    root = make_checkout()
    repository, here = GitRepository(), str(root)
    commit = repository.commit(here)
    assert repository.branch(here) == "main" and len(commit) == 40
    assert repository.outdated(here, commit, ["docs/lending.md"]) == ""
    assert repository.outdated(here, commit, []) == ""
    assert repository.outdated(here, "", []) == UNKNOWN_COMMIT
    assert repository.outdated(here, "0" * 40, ["docs/lending.md"]) == UNKNOWN_COMMIT

    # An edit that is not committed yet counts; a file the note does not name does not.
    (root / "docs" / "lending.md").write_text("# Lending rules\n\nAll changed.\n")
    assert repository.outdated(here, commit, ["docs/lending.md"]) == "docs/lending.md changed since"
    assert repository.outdated(here, commit, ["docs/api.md"]) == ""
    git(root, "commit", "-q", "-am", "edit")
    assert repository.outdated(here, commit, ["docs/lending.md", "docs/api.md"]) == "docs/lending.md changed since"

    # A commit of a branch this checkout is not on.
    git(root, "checkout", "-q", "-b", "side", commit)
    (root / "docs" / "api.md").write_text("# API\n\nSide work.\n")
    git(root, "commit", "-q", "-am", "side")
    side = repository.commit(here)
    assert repository.branch(here) == "side"
    git(root, "checkout", "-q", "main")
    assert repository.outdated(here, side, []) == NOT_IN_HISTORY
    git(root, "checkout", "-q", "--detach")
    assert repository.branch(here) == ""
