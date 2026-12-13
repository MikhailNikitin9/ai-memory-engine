"""Call lines of the "A calls B" lines: the search in a body, the reader of a checkout's files. No database."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from conftest import git
from memory_engine.adapters.sources.code import MAX_BYTES, CheckoutCode
from memory_engine.domain.config import QueryConfig
from memory_engine.domain.models import CURRENT, Answer, CallSite, Hit
from memory_engine.pipeline import calls, context

SCHEDULER = "src/library/scheduler.py"
BODY = "\n".join([
    "def run(jobs):",            # 1  the definition line: `run` and `renew` here are not calls
    "    renew(jobs[0])",        # 2
    "    prerenew(jobs)",        # 3  another name
    "    renew_all(jobs)",       # 4  another name
    "    for job in jobs:",      # 5
    "        value = renew(job)",  # 6
    "    return renew",          # 7  a reference
    "",                          # 8
    "def later():",              # 9
    "    renew(None)",           # 10 the body of the next function
])  # fmt: skip


class Reader:
    def __init__(self, texts: Mapping[str, str | None]) -> None:
        self.texts = texts
        self.asked: list[list[str]] = []

    def read(self, root: str, paths: Sequence[str]) -> Mapping[str, str | None]:
        self.asked.append(list(paths))
        return {p: self.texts[p] for p in paths if p in self.texts}


def caller(path: str = "a.py", start: int = 1, end: int | None = 9, name: str = "renew", line: int = 1) -> Hit:
    return Hit(-1, path, line, line, "run()", "run() calls renew()", CURRENT, "graph", 1.0, related=True,
               call=CallSite(path, start, end, name, True))  # fmt: skip


def test_the_line_of_a_caller_gives_way_to_the_lines_of_the_call() -> None:
    assert calls.find(BODY, "renew", 1, 9) == (2, 6, 7)
    assert calls.find(BODY, "renew", 1, None) == (2, 6, 7, 10)  # no end known: to the end of the file
    assert calls.find(BODY, "run", 1, 9) == ()  # the definition line is not a call
    assert calls.find("def run():\n" + "    pass\n" * calls.MAX_LINES + "    renew()\n", "renew", 1, None) == ()
    (found,) = calls.locate([caller()], "/root", Reader({"a.py": BODY}))
    assert (found.line_start, found.line_end, found.call_lines) == (2, 2, (2, 6, 7))
    assert found.text == "run() calls renew()"
    (many,) = calls.locate([replace(caller(end=None), chunk_id=-9)], "/root", Reader({"a.py": BODY}))
    assert many.call_lines == (2, 6, 7, 10)
    answer = Answer("p", "/root", "abc", "who calls renew", "default", 0, 1, 0.0, {}, {}, weak=False)
    built = context.build(answer, [], QueryConfig(), related=[found, many])
    assert built.text.splitlines()[-2:] == ["- a.py:2,6,7 · run() calls renew()",
                                            "- a.py:2,6,7 +1 more · run() calls renew()"]  # fmt: skip
    assert [(f.call_path, f.call_lines) for f in built.related] == [("a.py", (2, 6, 7)), ("a.py", (2, 6, 7, 10))]


def test_the_callee_keeps_its_definition_line_and_names_the_call_lines() -> None:
    callee = Hit(-2, "b.py", 40, 40, "renew()", "run() calls renew()", CURRENT, "graph", 1.0, related=True,
                 call=CallSite("a.py", 1, 9, "renew", False))  # fmt: skip
    (found,) = calls.locate([callee], "/root", Reader({"a.py": BODY}))
    assert (found.path, found.line_start, found.call_lines) == ("b.py", 40, (2, 6, 7))
    assert found.text == "run() calls renew() (called at a.py:2,6,7)"
    answer = Answer("p", "/root", "abc", "what does run call", "default", 0, 1, 0.0, {}, {}, weak=False)
    built = context.build(answer, [], QueryConfig(), related=[found])
    assert built.text.splitlines()[-1] == "- b.py:40 · run() calls renew() (called at a.py:2,6,7)"


def test_a_call_that_is_not_found_keeps_the_definition_line_and_says_so() -> None:
    other = Hit(-3, "a.py", 1, 1, "a.py", "a.py contains run()", CURRENT, "graph", 1.0, related=True)
    hits = [caller(name="dispatch"), caller("gone.py"), caller("big.py"), other]
    reader = Reader({"a.py": BODY, "big.py": None})
    located = calls.locate(hits, "/root", reader)
    assert [(h.line_start, h.call_lines) for h in located] == [(1, ())] * 4
    assert [h.text for h in located] == [
        "run() calls renew() (definition line; call not located)",  # an alias, a dynamic call
        "run() calls renew() (definition line; call not located)",  # the file is gone or may not be read
        "run() calls renew() (definition line; call not located: file too large to read)",
        "a.py contains run()",
    ]
    assert reader.asked == [["a.py", "gone.py", "big.py"]]  # each file once
    # A line of the file as it is now, or none: a body that moved since the graph was built is not guessed at.
    (moved,) = calls.locate([caller(start=9, end=None, name="run")], "/root", Reader({"a.py": BODY}))
    assert moved.call_lines == () and moved.text.endswith("(definition line; call not located)")


def test_work_per_answer_is_bounded_and_the_line_says_so() -> None:
    paths = [f"f{n}.py" for n in range(calls.MAX_FILES + 1)]
    reader = Reader(dict.fromkeys(paths, BODY))
    located = calls.locate([caller(p) for p in paths], "/root", reader)
    assert reader.asked == [paths[: calls.MAX_FILES]]
    assert all(h.call_lines == (2, 6, 7) for h in located[:-1])
    assert located[-1].call_lines == () and located[-1].text == (
        f"run() calls renew() (definition line; call not located: over {calls.MAX_FILES} files to read)")


def test_only_files_git_lists_and_never_a_file_kept_from_the_index(make_graph_checkout: Callable[..., Path]) -> None:
    root = make_graph_checkout()
    (root / ".gitignore").write_text("ignored.py\n")
    for name in ("ignored.py", "secrets.py", ".env.py", "src/library/private.py", "src/[...rest]/+page.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("renew_loan('x')\n")
    (root / "src" / "link.py").symlink_to(root / "src" / "library" / "loans.py")
    (root / "src" / "big.py").write_text("x" * (MAX_BYTES + 1))
    asked = [SCHEDULER, "ignored.py", "secrets.py", ".env.py", "src/library/private.py", "src/library/gone.py",
             "src/[...rest]/+page.py", "src/link.py", "src/big.py", "../outside.py", str(root / SCHEDULER)]  # fmt: skip
    read = CheckoutCode(never=("**/private.py",)).read(str(root), asked)
    # Listed by git (tracked, or new and not ignored), no symlink, not a secret pattern, not the project's `never`.
    assert sorted(read) == ["src/[...rest]/+page.py", "src/big.py", SCHEDULER]
    assert read["src/big.py"] is None and read["src/[...rest]/+page.py"] == "renew_loan('x')\n"
    assert 'renew_loan("copy-1")' in (read[SCHEDULER] or "")
    assert CheckoutCode().read(str(root), ["secrets.py", "../outside.py"]) == {}
    git(root, "rm", "-q", "--cached", SCHEDULER)
    (root / ".gitignore").write_text("src/library/scheduler.py\n")
    assert CheckoutCode().read(str(root), [SCHEDULER]) == {}
