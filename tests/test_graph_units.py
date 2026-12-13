"""The graph and decision sources, the graph's place in fusion and the per-kind pass line. No database."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conftest import GRAPH, git
from memory_engine.adapters.sources import decisions_md, graphify
from memory_engine.domain.config import ProjectConfig, preset, with_options
from memory_engine.domain.models import Answer, Checkout, FusedHit, Hit, LegHits, Scope, SyncReport
from memory_engine.errors import SourceError
from memory_engine.pipeline import context, evaluation
from memory_engine.pipeline.fusion import merge
from memory_engine.pipeline.search import search
from memory_engine.pipeline.tokens import estimate_tokens
from test_pipeline_units import FakeRetriever, hit

EXPORT = (GRAPH / "graph" / "graph.json").read_bytes()


def test_graph_export_becomes_nodes_edges_and_symbols(tmp_path: Path) -> None:
    graph = graphify.parse(EXPORT, str(tmp_path), 100.0)
    nodes = {n.key: n for n in graph.nodes}
    assert len(nodes) == 17 and nodes["loanscheduler"].line == 11 and nodes["loanscheduler"].kind == "code"
    assert nodes["basejob"].path is None and nodes["hourly_wakeup"].line is None
    assert len(graph.edges) == 17  # the edge to a node the export does not have is dropped
    assert {e.confidence for e in graph.edges} == {"EXTRACTED", "INFERRED", "AMBIGUOUS"}
    assert graph.built_at_commit is None
    stamped = EXPORT.replace(b'"directed"', b'"built_at_commit": "ABCDEF0123", "directed"', 1)
    assert graphify.parse(stamped, str(tmp_path), 100.0).built_at_commit == "abcdef0123"
    for not_a_commit in (b'"--output=x"', b'"HEAD"', b"7"):
        other = EXPORT.replace(b'"directed"', b'"built_at_commit": ' + not_a_commit + b', "directed"', 1)
        assert graphify.parse(other, str(tmp_path), 100.0).built_at_commit is None
    assert len(graph.symbols) == 13  # the export names LoanScheduler twice; the answer shows it once
    symbols = {s.name: s for s in graph.symbols}
    # Code nodes with a file; the decoration of callables is not part of the name.
    assert set(symbols) == {"scheduler.py", "LoanScheduler", "run", "loans.py", "renew_loan", "send_reminder",
                            "purge_sessions", "notify.py", "gone.py", "DueClock"}  # fmt: skip
    # A name the files use and nothing holds is a mention, in each file that names it; a node that is held
    # by its file or class, or is a file, is a definition.
    assert sorted((s.path, s.kind) for s in graph.symbols if s.name == "DueClock") == [
        ("src/library/gone.py", "mention"), ("src/library/notify.py", "mention"),
        ("src/library/scheduler.py", "mention")]  # fmt: skip
    assert [s.name for s in graph.symbols if s.kind == "mention"] == ["DueClock"] * 3
    assert [symbols[n].kind for n in ("scheduler.py", "LoanScheduler", "run", "renew_loan")] == [
        "file", "symbol", "method", "function"]  # fmt: skip
    assert symbols["run"].path == "src/library/scheduler.py" and symbols["run"].line == 12
    assert graph.source_hash == graphify.parse(EXPORT, str(tmp_path), 5.0).source_hash


def test_graph_paths_are_relative_to_the_checkout(tmp_path: Path) -> None:
    export = {"nodes": [
        {"id": "in", "label": "a()", "file_type": "code", "source_file": f"{tmp_path}/src/a.py",
         "source_location": "L4"},
        {"id": "out", "label": "b()", "file_type": "code", "source_file": "/elsewhere/b.py",
         "source_location": "L1"},
        {"id": "in", "label": "duplicate id", "file_type": "code", "source_file": "x.py"},
        "not a node",
    ], "edges": [{"source": "in", "target": "out", "relation": "calls", "confidence": "extracted"}]}  # fmt: skip
    graph = graphify.parse(json.dumps(export).encode(), str(tmp_path), 0.0)
    assert [(n.key, n.path, n.line) for n in graph.nodes] == [("in", "src/a.py", 4), ("out", "/elsewhere/b.py", 1)]
    assert graph.edges[0].confidence == "EXTRACTED"
    for broken in (b"{not json", b"[]", b'{"nodes": 3}'):
        with pytest.raises(SourceError):
            graphify.parse(broken, str(tmp_path), 0.0)


def test_graph_file_notes_compare_with_the_commit_of_the_graph(tmp_path: Path) -> None:
    root = str(tmp_path)
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text("x = 1\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "a.py", "b.py")
    git(tmp_path, "commit", "-q", "-m", "built here")
    commit = git(tmp_path, "rev-parse", "HEAD")
    paths = ["a.py", "b.py", "c.py", "d.py", "/elsewhere/b.py", "../a.py"]
    gone = dict.fromkeys(paths[3:], "file not in this checkout")
    not_there = f"freshness not verified: the file is not in commit {commit[:12]} the graph was built at"
    assert graphify.file_notes(root, paths, commit) == ({"a.py": "", "b.py": "", "c.py": not_there, **gone}, "")

    os.utime(tmp_path / "a.py", (2_000_000_000, 2_000_000_000))  # a new time is not a change
    (tmp_path / "b.py").write_text("x = 2\n")
    os.utime(tmp_path / "b.py", (1000, 1000))  # and an old time does not hide one
    changed = "file changed since the graph was built"
    assert graphify.file_notes(root, paths[:2], commit)[0] == {"a.py": "", "b.py": changed}
    git(tmp_path, "commit", "-qam", "later")
    assert graphify.file_notes(root, paths[:2], commit) == ({"a.py": "", "b.py": changed}, "")

    unverified = dict.fromkeys(paths[:3], "freshness not verified")
    notes, said = graphify.file_notes(root, paths, None)
    assert notes == {**unverified, **gone}
    assert said.endswith("cannot be verified: the graph export does not name the commit it was built at")
    notes, said = graphify.file_notes(root, paths, "0123456789abcdef")
    assert notes == {**unverified, **gone} and "commit 0123456789ab the graph was built at is not in" in said
    assert graphify.file_notes(root, paths[3:], None) == (gone, "")  # nothing to compare, nothing to say


def test_leg_notes_reach_the_header() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
    hits = LegHits([code(7, match=1.0)])
    hits.notes = ("`routes` has 9 definitions, at most 5 shown", "graph hits not shown (1)")
    graph = FakeRetriever("graph", [])
    graph.search = lambda query, scope, k: hits  # type: ignore[method-assign]
    answer = search("q", scope, preset(), {"graph": graph}, {}, SyncReport(3, 0, 0, 5.0))
    assert answer.leg_notes == {"graph": list(hits.notes)}
    assert "# graph: `routes` has 9 definitions, at most 5 shown; graph hits not shown (1)" in answer.text.splitlines()
    plain = search("q", scope, preset(), {"graph": FakeRetriever("graph", [code(7)])}, {}, SyncReport(3, 0, 0, 5.0))
    assert not plain.leg_notes and "# graph:" not in plain.text


def test_graph_source_says_why_there_is_no_graph(tmp_path: Path) -> None:
    source = graphify.GraphifySource()
    config = ProjectConfig(name="p", graph_path="out/graph.json")
    with pytest.raises(SourceError, match=r"out/graph.json: not found in this checkout"):
        source.fingerprint(str(tmp_path), config)
    with pytest.raises(SourceError, match="must stay inside the project"):
        source.fingerprint(str(tmp_path), ProjectConfig(name="p", graph_path="../graph.json"))

    (tmp_path / "out").mkdir()
    file = tmp_path / "out" / "graph.json"
    file.write_bytes(EXPORT)
    first, built = source.fingerprint(str(tmp_path), config)
    assert built == file.stat().st_mtime and source.load(str(tmp_path), config).source_hash == first
    assert source.fingerprint(str(tmp_path), config)[0] == first

    file.write_bytes(b"{broken")
    os.utime(file, (built + 10, built + 10))
    assert source.fingerprint(str(tmp_path), config)[0] != first  # a changed export is seen at once
    with pytest.raises(SourceError, match=r"out/graph.json: not valid JSON"):
        source.load(str(tmp_path), config)
    with pytest.raises(SourceError, match="not valid JSON"):  # and is not parsed again while it stays as it is
        source.fingerprint(str(tmp_path), config)


def test_decision_log_index_and_bodies(tmp_path: Path) -> None:
    index = decisions_md.parse_index((GRAPH / "docs" / "DECISIONS.md").read_text())
    assert [(d, s) for d, s, _ in index.values()] == [
        ("2026-01-20", "active"), ("2026-01-12", "superseded"), ("2025-12-03", "active")]  # fmt: skip
    assert decisions_md.parse_index("| 2026-02-30 | active | not a date |\n2026-02-01 | kept | Plain title") == {
        ("2026-02-01", "plain title"): ("2026-02-01", "kept", "Plain title")}  # fmt: skip
    bodies = decisions_md.parse_bodies(
        "## 2026-01-20 — A\n```\n## 2026-01-19 — in a fence\n```\n### 2026-01-18: B\n# No date"
    )
    assert bodies == [("2026-01-20", "A", 1), ("2026-01-18", "B", 5)]

    config = ProjectConfig(name="p", decisions_index="docs/DECISIONS.md", decisions_bodies="docs/decisions/*.md")
    log = decisions_md.DecisionsMdSource().read(str(GRAPH), config)
    by_title = {d.title.split()[0]: d for d in log.decisions}
    assert len(log.decisions) == 4
    assert (by_title["Reminders"].status, by_title["Reminders"].line) == ("active", 3)
    assert by_title["Loans"].status == "superseded" and by_title["Loans"].refs == ("lib-7",)
    assert by_title["Walrus"].status == "" and by_title["Walrus"].file_hash  # a body the index does not list
    assert by_title["One"].file_hash is None and by_title["One"].date == "2025-12-03"  # an index line without a body
    assert decisions_md.DecisionsMdSource().read(str(GRAPH), config).source_hash == log.source_hash
    with pytest.raises(SourceError):
        decisions_md.DecisionsMdSource().read(str(tmp_path), ProjectConfig(name="p", decisions_bodies="../*.md"))


def code(n: int, match: float = 0.0) -> Hit:
    return Hit(-n, f"src/{n}.py", n, n, f"symbol_{n}()", f"symbol {n}", "current", "graph", 1.0 / n, match)


def test_merge_gives_the_graph_ranking_equal_standing() -> None:
    documents = [FusedHit(hit(n), 1.0, ("fulltext", "semantic")) for n in (1, 2, 3)]
    shared = Hit(2, "a.md", 2, 2, "Doc > Section 2", "text 2", "current", "graph", 1.0, 0.0)
    fused = merge(documents, [code(7), shared, code(8)], "graph")
    # The section both rankings hold leads; then the rankings alternate, the documents first at equal score.
    assert [f.hit.chunk_id for f in fused] == [2, 1, -7, 3, -8]
    assert fused[0].legs == ("fulltext", "semantic", "graph") and fused[2].legs == ("graph",)
    assert merge(documents, [], "graph") == [FusedHit(f.hit, 1 / (60 + n), f.legs) for n, f in enumerate(documents, 1)]


def test_graph_leg_votes_only_when_the_question_names_a_symbol() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
    report = SyncReport(3, 0, 0, 5.0, graph="2026-01-02 03:04")
    words = FakeRetriever("fulltext", [hit(n, match=0.9) for n in (1, 2, 3)])
    meaning = FakeRetriever("semantic", [hit(n, leg="semantic") for n in (2, 4)])

    silent = search("q", scope, with_options(preset(), detail="full"),
                    {"fulltext": words, "semantic": meaning, "graph": FakeRetriever("graph", [])}, {},
                    report)  # fmt: skip
    without = search("q", scope, preset(), {"fulltext": words, "semantic": meaning}, {"graph": "no export"}, report)
    assert [f.line_start for f in silent.fragments] == [f.line_start for f in without.fragments] == [2, 1, 4, 3]
    assert silent.left_out == {"graph": "the question names no symbol of the code graph"}
    assert "left out of the ranking: graph (the question names no symbol" in silent.text
    assert "graph" in silent.leg_ms and "graph of 2026-01-02 03:04" in silent.text.splitlines()[1]
    assert without.missing == {"exact": "not available", "graph": "no export", "rerank": "not available"}
    assert not without.left_out

    graph = FakeRetriever("graph", [code(7, match=1.0), code(8)])
    answer = search("q", scope, preset(), {"fulltext": words, "semantic": meaning, "graph": graph}, {}, report)
    assert [f.line_start for f in answer.fragments] == [2, 7, 1, 8, 4, 3]
    assert answer.fragments[1].legs == ("graph",) and not answer.left_out
    assert "2. src/7.py:7 · symbol_7() [graph]" in answer.text

    # A lookup the documents know nothing about: the definition is the answer and it is not a weak one.
    noise = FakeRetriever("fulltext", [hit(1, match=0.2)])
    answer = search("q", scope, preset(), {"fulltext": noise, "graph": graph}, {}, report)
    assert [f.line_start for f in answer.fragments] == [7, 8] and not answer.weak
    assert set(answer.left_out) == {"fulltext"}


def neighbour(n: int, text: str = "") -> Hit:
    return Hit(-n, f"src/{n}.py", n, n, f"symbol_{n}()", text or f"symbol_{n}() calls symbol_7()", "current", "graph",
               1.0 / n, 0.0, related=True)  # fmt: skip


def test_neighbours_are_listed_after_the_fragments_not_ranked() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
    report = SyncReport(3, 0, 0, 5.0)
    words = FakeRetriever("fulltext", [hit(n, match=0.9) for n in (1, 2, 3)])
    section = Hit(3, "a.md", 3, 3, "Doc > S3", "## S3\ntext 3", "current", "graph", 1.0, 0.0, related=True)
    other = Hit(9, "b.md", 4, 8, "Other > Jobs", "## Jobs\nbody", "history", "graph", 1.0, 0.0, related=True)
    graph = FakeRetriever("graph", [code(7, match=1.0), neighbour(8), section, other, neighbour(9)])
    answer = search("q", scope, with_options(preset(), detail="full"), {"fulltext": words, "graph": graph}, {}, report)
    # The definition alternates with the documents; no neighbour takes a place among them or adds a vote.
    assert [(f.line_start, f.legs) for f in answer.fragments] == [
        (1, ("fulltext",)), (7, ("graph",)), (2, ("fulltext",)), (3, ("fulltext",))]  # fmt: skip
    # A section already among the fragments is not listed again; the others keep the order of the leg.
    assert [f.line_start for f in answer.related] == [8, 4, 9] and answer.related_found == 3
    assert answer.text.splitlines()[-4:] == [
        "# 3 linked to what the question names, one step away (graph), not ranked against the fragments",
        "- src/8.py:8 · symbol_8() calls symbol_7()",
        "- b.md:4-8 · Other > Jobs (history)",
        "- src/9.py:9 · symbol_9() calls symbol_7()",
    ]
    assert answer.tokens == estimate_tokens(answer.text)

    # Neighbours of a symbol that is itself out of scope are still an answer, not "no match".
    only = search("q", scope, preset(), {"graph": FakeRetriever("graph", [neighbour(8)])}, {}, report)
    assert not only.fragments and len(only.related) == 1 and "no match" not in only.text


def test_neighbour_lines_are_kept_and_the_fragments_give_way() -> None:
    def build(budget: int) -> Answer:
        return context.build(Answer("p", "/tmp/p", "abc", "q", "default", 0, 3, 1.0, {}, {}, False), many,
                             with_options(preset(), token_budget=budget, detail="full"), None, lines)  # fmt: skip

    long_text = "## Heading\n" + "A reader keeps the loan for a period of days. " * 60
    many = [FusedHit(hit(n, text=long_text), 1.0 / n, ("fulltext",)) for n in range(1, 11)]
    lines = [neighbour(n, f"symbol_{n}() calls symbol_7() " + "from a long place " * 3) for n in range(20, 40)]
    # The fragments alone fill the budget: every line is still listed, after them, and fragments are dropped.
    alone = context.build(Answer("p", "/tmp/p", "abc", "q", "default", 0, 3, 1.0, {}, {}, False), many,
                          with_options(preset(), detail="full"))  # fmt: skip
    assert len(alone.fragments) == 10
    full = build(alone.tokens)
    assert preset().min_fragments <= len(full.fragments) < 10 and len(full.related) == full.related_found == 20
    assert full.fragments[0].quote and "of them fit the token budget" not in full.text
    assert full.text.splitlines()[-1].startswith("- src/39.py:39 · symbol_39() calls symbol_7()")
    assert full.tokens == estimate_tokens(full.text) <= alone.tokens
    # Lines are dropped, from the end, only when the fragments are at their minimum; the answer says how many.
    tight = build(300)
    assert len(tight.fragments) == preset().min_fragments and not any(f.quote for f in tight.fragments)
    assert 0 < len(tight.related) < tight.related_found == 20
    assert [f.line_start for f in tight.related] == list(range(20, 20 + len(tight.related)))
    assert f"not ranked against the fragments, {len(tight.related)} of them fit the token budget" in tight.text
    assert tight.tokens == estimate_tokens(tight.text) <= 300


def test_graph_leg_says_why_it_shows_nothing_for_a_symbol_it_knows() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"), path_prefix="docs/")
    empty = LegHits()
    empty.nothing = "`symbol_7()` is in the code graph, but it and what it is linked to are outside docs/"
    words = FakeRetriever("fulltext", [hit(1, match=0.9)])
    graph = FakeRetriever("graph", [])
    graph.search = lambda query, scope, k: empty  # type: ignore[method-assign]
    answer = search("q", scope, preset(), {"fulltext": words, "graph": graph}, {}, SyncReport(3, 0, 0, 5.0))
    assert answer.left_out == {"graph": empty.nothing}
    assert "names no symbol" not in answer.text and f"# left out of the ranking: graph ({empty.nothing})" in answer.text


def test_evaluation_counts_a_neighbour_line_after_the_fragments() -> None:
    q = evaluation.Question("what calls x", "src/8.py", "symbol_8()", kind="callers")
    fragments = [{"path": "a.md", "heading_trail": "Doc"}, {"path": "src/7.py", "heading_trail": "symbol_7()"}]
    related = [{"path": "src/9.py", "heading_trail": "symbol_9()"}, {"path": "src/8.py", "heading_trail": "symbol_8()"}]
    assert evaluation.rank_of(q, fragments, False) is None
    assert evaluation.rank_of(q, fragments, False, related) == 4  # two fragments, then the second line
    assert evaluation.rank_of(evaluation.Question("x", None), fragments, False, related) is None


def test_pass_line_of_the_code_kinds() -> None:
    def line(kind: str, ranks: list[int | None]) -> tuple[object, ...]:
        (r,) = evaluation.summarise(results(kind, ranks)).lines
        return (r.line.name, r.top5, r.top3, r.top1, r.found, r.need5, r.need3, r.need1, r.need_found, r.met)

    # A looked-up name: the definition in the top 3, every time.
    assert line("symbol", [1, 2, 3]) == ("symbol", 3, 3, 1, 3, None, 3, None, None, True)
    assert line("symbol", [1, 2, 4])[-2:] == (None, False)
    # A document question that names a symbol keeps its section in the top 5.
    assert line("symboldoc", [1, 5]) == ("symbol in prose", 2, 1, 1, 2, 2, None, None, None, True)
    assert not line("symboldoc", [1, 6])[-1]
    # A neighbour asked for has to be in the answer, wherever it stands; the count is reported.
    assert line("callers", [4, 12, 30]) == ("neighbours", 1, 0, 0, 3, None, None, None, 3, True)
    assert line("callers", [4, 12, None])[-6:] == (2, None, None, None, 3, False)
    # A misspelt name is reported, not judged.
    assert line("symbolfuzzy", [None, None]) == ("inexact symbol", 0, 0, 0, 0, None, None, None, None, True)
    assert evaluation.summarise(results("symbolfuzzy", [None]) + results("words", [1])).passed
    assert not evaluation.summarise(results("callers", [None]) + results("words", [1])).passed


class Notes:
    def notes(self, scope: Scope, chunk_ids: list[int]) -> dict[int, str]:
        return {i: "decision 2026-01-12, superseded" for i in chunk_ids if i == 2}


def test_decision_notes_reach_the_answer() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
    words = FakeRetriever("fulltext", [hit(n, match=0.9) for n in (1, 2)])
    answer = search("q", scope, with_options(preset("fast"), detail="full"), {"fulltext": words}, {},
                    SyncReport(3, 0, 0, 5.0), annotator=Notes())  # fmt: skip
    assert [f.note for f in answer.fragments] == ["", "decision 2026-01-12, superseded"]
    assert answer.text.splitlines()[-2].endswith("[fulltext] · decision 2026-01-12, superseded")


def results(kind: str, ranks: list[int | None]) -> list[evaluation.Result]:
    return [evaluation.Result(evaluation.Question("q", "a.md", kind=kind), rank, 900, 50.0) for rank in ranks]


def test_pass_line_is_per_kind() -> None:
    plain = results("words", [1] * 16 + [4] * 4) + results("identifier", [5] * 4 + [None])
    plain += results("wordform", [9] * 3)
    none = results("none", [1] * 9 + [None])
    cross = results("crosslang", [3] * 5 + [None] * 5)
    summary = evaluation.summarise(plain + none + cross)
    assert [(r.line.name, r.total, r.top5, r.top1, r.need5, r.need1, r.met) for r in summary.lines] == [
        ("plain", 28, 24, 16, 24, 16, True),
        ("no answer", 10, 9, 9, None, 9, True),
        ("cross-language", 10, 5, 0, 5, None, True),  # its top 1 is reported, not judged
    ]
    assert summary.passed and (summary.top5, summary.top1) == (38, 25)

    assert not evaluation.summarise(plain[1:] + results("words", [2]) + none + cross).passed  # 15 top 1 of 28
    assert not evaluation.summarise(plain + none[1:] + results("none", [None]) + cross).passed  # 8 of 10 said so
    assert not evaluation.summarise(plain + none + cross[1:] + results("crosslang", [None])).passed  # 4 in the top 5
    # A set without a kind skips its line; the share is kept (14 of 7 words -> 6 and 4); other kinds are reported.
    small = evaluation.summarise(results("words", [1] * 4 + [3] * 2 + [None]) + results("custom", [None] * 3))
    assert [(r.line.name, r.need5, r.need1, r.met) for r in small.lines] == [("plain", 6, 4, True)]
    assert small.passed and small.by_kind["custom"] == (3, 0, 0)
    assert not evaluation.summarise(results("words", [1] * 3 + [3] * 3 + [None])).passed
    over = [evaluation.Result(evaluation.Question("q", "a.md", kind="words"), 1, 1501, 50.0)]
    assert not evaluation.summarise(plain + none + cross + over).passed  # one answer over the token line
