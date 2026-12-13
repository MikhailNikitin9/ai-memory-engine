"""The short layout of an answer (the default) against the full one."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from memory_engine.domain.config import preset, with_options
from memory_engine.domain.models import NO_SYMBOL, Answer, Checkout, FusedHit, Hit, LegHits, Scope, SyncReport
from memory_engine.pipeline import context
from memory_engine.pipeline.search import search
from memory_engine.pipeline.tokens import estimate_tokens
from test_graph_units import code, neighbour
from test_pipeline_units import FakeRetriever, hit

SCOPE = Scope(Checkout(1, 1, "p", "/tmp/p", "396ec5cb0123456789abcdef"))
REPORT = SyncReport(3, 0, 0, 5.0)
FULL = with_options(preset("fast"), detail="full")
# All four legs, no reranker: for the questions the graph leg has a say in.
LEGS = with_options(preset(), rerank=False)
LONG = "## Heading\n" + "A reader keeps the loan for a period of days. " * 60


def words(count: int = 9, text: str = LONG, match: float = 0.9) -> dict[str, Any]:
    return {"fulltext": FakeRetriever("fulltext", [hit(n, text=text, match=match, path=f"docs/d{n}.md")
                                                   for n in range(1, count + 1)]),
            "exact": FakeRetriever("exact", []), "semantic": FakeRetriever("semantic", [])}  # fmt: skip


class AsIs:
    """A leg that hands over its hits with what it says about them."""

    def __init__(self, hits: LegHits) -> None:
        self.name, self.hits = "graph", hits

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        return self.hits


def header(text: str) -> list[str]:
    lines = text.splitlines()
    return lines[: next(i for i, line in enumerate(lines) if not line.startswith("# "))]


def test_header_is_one_line_when_nothing_unusual_happened() -> None:
    report = replace(REPORT, graph="2026-01-02 03:04", graph_commit="396ec5cb0123")
    answer = search("loan period", SCOPE, LEGS, {**words(), "graph": AsIs(LegHits())}, {}, report)
    assert header(answer.text) == ["# project p · HEAD 396ec5cb · 9 matches"]
    # The routine facts are in the JSON, not in the text.
    assert answer.left_out == {"graph": NO_SYMBOL} and answer.leg_ms and answer.detail == "short"
    assert "ms" not in answer.text and "left out" not in answer.text and "/tmp/p" not in answer.text
    full = search("loan period", SCOPE, with_options(LEGS, detail="full"),
                  {**words(), "graph": AsIs(LegHits())}, {}, report)  # fmt: skip
    assert len(header(full.text)) == 3 and "left out of the ranking: graph" in full.text


def test_every_warning_keeps_its_own_line() -> None:
    def said(report: SyncReport = REPORT, legs: dict[str, Any] | None = None, **options: Any) -> list[str]:
        config = LEGS if legs else preset("fast")
        return header(search("loan period", SCOPE, config, legs or words(), {}, report, **options).text)

    assert said(replace(REPORT, files_reindexed=2))[1] == "# index: 2 of 3 files re-indexed just now"
    stale = replace(REPORT, graph="2026-01-02 03:04", graph_commit="c5430086dd2e")
    # The graph's age is a warning only for an answer that carries something from the graph.
    assert said(stale)[1:] == []
    linked = {**words(), "graph": AsIs(LegHits([code(7, match=1.0)]))}
    assert ("# graph of 2026-01-02 03:04, built at commit c5430086 — not the current HEAD 396ec5cb: code links may"
            " be outdated") in said(stale, linked)  # fmt: skip
    unknown = said(replace(REPORT, graph="2026-01-02 03:04"), linked)
    assert "# graph of 2026-01-02 03:04, built at an unknown commit" in unknown
    assert said(partial={"fulltext": "half indexed"})[1] == "# not available: fulltext (half indexed)"

    # A leg left out for a reason other than "no symbol named" is a warning; so is what a leg says of its hits.
    noted = LegHits([code(7, match=1.0)])
    noted.notes = ("graph hits not shown (1)",)
    low = {**words(), "exact": FakeRetriever("exact", [hit(8, match=0.2)]), "graph": AsIs(noted)}
    lines = said(legs=low)
    assert "# left out of the ranking: exact (its best hit covers 20% of the question's key words)" in lines
    assert "# graph: graph hits not shown (1)" in lines
    silent = LegHits()
    silent.nothing = "`renew` is defined in a file outside the scope"
    lines = said(legs={**words(), "graph": AsIs(silent)})
    assert lines[1] == "# left out of the ranking: graph (`renew` is defined in a file outside the scope)"

    # The grade of the match, the empty answer and the budget that shows nothing.
    weak = header(search("loan period", SCOPE, preset("fast"), words(match=0.2), {}, REPORT).text)
    assert weak[0] == "# project p · HEAD 396ec5cb · 9 candidates" and weak[-1].startswith("# weak match: ")
    assert search("q", SCOPE, preset("fast"), {"fulltext": FakeRetriever("fulltext", [])}, {}, REPORT).text.endswith(
        "# no match in this checkout")  # fmt: skip
    answer = Answer("p", "/tmp/p", "abc", "q", "fast", 0, 3, 1.0, {}, {}, False, match="meaning")
    assert "# matched by meaning, not by the question's words" in context.build(
        answer, [FusedHit(hit(1), 1.0, ("semantic",))], preset()).text  # fmt: skip
    tiny = context.build(Answer("p" * 300, "/tmp/p", "abc", "q", "fast", 0, 3, 1.0, {}, {}, False),
                         [FusedHit(hit(1), 1.0, ("fulltext",))], with_options(preset(), token_budget=20))  # fmt: skip
    assert "1 matches, but the token budget is too small to show any" in tiny.text


def test_two_fragments_are_quoted_and_the_rest_are_addresses() -> None:
    answer = search("loan period", SCOPE, preset("fast"), words(), {}, REPORT)
    assert len(answer.fragments) == context.SHORT_FRAGMENTS == 7
    first, second = answer.fragments[:2]
    assert context.SHORT_QUOTE_CHARS == (1200, 800)
    assert 1100 < len(first.quote) <= 1200 and 700 < len(second.quote) <= 800
    assert first.truncated and second.truncated and first.quote.endswith("; all in lines 1-6]")
    assert all((f.quote, f.truncated) == ("", False) for f in answer.fragments[2:])
    body = [line for line in answer.text.splitlines() if not line.startswith("# ")]
    assert body[0] == "1. docs/d1.md:1-6 · Doc > S1 [fulltext]" and body[1] == "   " + first.quote
    assert body[4:] == [f"{n}. docs/d{n}.md:{n}-{n + 5} · S{n}" for n in range(3, 8)]
    assert answer.text.splitlines()[-1] == (
        "# more: read path:lines for the full text · narrow with in=docs/ · all quotes with detail=full")
    assert answer.tokens == estimate_tokens(answer.text) < 800

    # A section that fits its allowance is quoted whole, with no mark.
    whole = search("loan period", SCOPE, preset("fast"), words(text="## Loan period\nA reader keeps a book."), {},
                   REPORT)  # fmt: skip
    assert whole.fragments[0].quote == "## Loan period A reader keeps a book." and not whole.fragments[0].truncated


def test_weak_and_nothing_found_keep_their_form() -> None:
    weak = search("loan period", SCOPE, preset("fast"), words(match=0.2), {}, REPORT)
    old = search("loan period", SCOPE, FULL, words(match=0.2), {}, REPORT)
    assert weak.weak and weak.fragments == old.fragments and "# more:" not in weak.text
    assert weak.text.splitlines()[1:] == old.text.splitlines()[2:]
    nothing = Answer("p", "/tmp/p", "abc", "q", "fast", 0, 3, 1.0, {}, {}, True, match="none")
    hits = [FusedHit(h, 1.0, ("fulltext",)) for h in words()["fulltext"].hits]
    lines = context.build(nothing, hits, preset()).text.splitlines()
    assert lines[1].startswith("# nothing found: ") and lines[2:] == [f"- docs/d{n}.md:{n}-{n + 5} · S{n}"
                                                                      for n in (1, 2, 3)]  # fmt: skip


def test_full_is_the_layout_as_it_was() -> None:
    report = replace(REPORT, graph="2026-01-02 03:04", graph_commit="396ec5cb0123")
    legs = {**words(), "graph": FakeRetriever("graph", [code(7, match=1.0), neighbour(8)])}
    answer = search("loan period", SCOPE, with_options(LEGS, detail="full"), legs, {}, report)
    lines = answer.text.splitlines()
    assert lines[0] == "# project p · checkout /tmp/p · HEAD 396ec5cb0123456789abcdef · preset default"
    assert lines[1].startswith("# index: 0 of 3 files re-indexed (5 ms) · legs: fulltext ")
    assert lines[1].endswith(" · graph of 2026-01-02 03:04") and lines[2] == "1. docs/d1.md:1-6 · Doc > S1 [fulltext]"
    assert answer.detail == "full" and len(answer.fragments) == 10 and all(f.quote for f in answer.fragments)
    sizes = [len(f.quote) for f in answer.fragments if f.legs == ("fulltext",)]
    assert max(sizes) <= context.LEAD_QUOTE_CHARS and min(sizes) > 100
    assert lines[-2:] == ["# 1 linked to what the question names, one step away (graph), not ranked against the "
                          "fragments", "- src/8.py:8 · symbol_8() calls symbol_7()"]  # fmt: skip
    assert "# more:" not in answer.text and answer.before is None and answer.after is None


def test_a_question_that_names_a_symbol_gets_the_linked_lines_first() -> None:
    legs = {**words(), "graph": FakeRetriever("graph", [code(7, match=1.0), neighbour(8), neighbour(9)])}
    lines = search("who calls symbol_7", SCOPE, LEGS, legs, {}, REPORT).text.splitlines()
    assert lines[:5] == [
        "# project p · HEAD 396ec5cb · 10 matches",
        "# 2 linked to what the question names, one step away (graph), not ranked against the fragments",
        "- src/8.py:8 · symbol_8() calls symbol_7()",
        "- src/9.py:9 · symbol_9() calls symbol_7()",
        "1. docs/d1.md:1-6 · Doc > S1 [fulltext]",
    ]
    # The grade of the documents stands with the documents, after the linked lines.
    meaning = FakeRetriever("semantic", [hit(n, leg="semantic", match=0.0, path=f"docs/d{n}.md") for n in (1, 2)])
    weak = search("who calls symbol_7", SCOPE, LEGS,
                  {**words(match=0.2), "semantic": meaning, "graph": FakeRetriever("graph", [neighbour(8)])}, {},
                  REPORT)  # fmt: skip
    starts = [line[:12] for line in weak.text.splitlines()]
    assert starts.index("# 1 linked t") < starts.index("# weak match") == starts.index("1. docs/d1.m") - 1


class Sections:
    def __init__(self) -> None:
        self.asked: list[tuple[str, int]] = []

    def around(self, scope: Scope, path: str, chunk_id: int) -> tuple[Hit | None, Hit | None]:
        self.asked.append((path, chunk_id))
        return None, Hit(99, path, 7, 12, "Doc > Renewals", "", "current", "", 0.0)


def test_sections_next_to_the_first_fragment_are_named() -> None:
    sections = Sections()
    answer = search("loan period", SCOPE, preset("fast"), words(), {}, REPORT, sections=sections)
    assert sections.asked == [("docs/d1.md", 1)]
    assert answer.text.splitlines()[-2] == "# next to 1 — after: docs/d1.md:7-12 · Renewals"
    assert answer.before is None and answer.after is not None and answer.after.line_start == 7
    # Not asked for in the full layout, for a weak answer or for a code location.
    search("loan period", SCOPE, FULL, words(), {}, REPORT, sections=sections)
    search("loan period", SCOPE, preset("fast"), words(match=0.2), {}, REPORT, sections=sections)
    search("symbol_7", SCOPE, LEGS, {**words(0), "graph": FakeRetriever("graph", [code(7, match=1.0)])}, {}, REPORT,
           sections=sections)  # fmt: skip
    assert len(sections.asked) == 1
    # A tight budget drops fragments down to the minimum, then this line, and only then shortens a quote.
    tight = search("loan period", SCOPE, with_options(preset("fast"), token_budget=600), words(), {}, REPORT,
                   sections=sections)  # fmt: skip
    assert tight.after is None and "# next to 1" not in tight.text and len(tight.fragments) == 5
    assert tight.tokens <= 600 and tight.fragments[0].quote


@pytest.mark.parametrize("detail", ["short", "full"])
@pytest.mark.parametrize("budget", [1500, 700, 300, 150])
def test_neither_layout_exceeds_the_budget(detail: str, budget: int) -> None:
    text = "## Heading\n" + "A reader keeps the loan for a period of days. Длинный русский текст. " * 60
    legs = {**words(12, text=text),
            "graph": FakeRetriever("graph", [code(7, match=1.0), *(neighbour(n) for n in range(20, 40))])}  # fmt: skip
    config = with_options(LEGS, token_budget=budget, detail=detail)
    answer = search("who calls symbol_7", SCOPE, config, legs, {}, REPORT, sections=Sections())
    assert answer.tokens == estimate_tokens(answer.text) <= budget
    assert all(f.truncated == (f.quote.endswith("]") or f.quote.endswith("…")) for f in answer.fragments)


def test_unknown_detail_is_refused() -> None:
    with pytest.raises(ValueError):
        with_options(preset(), detail="tiny")


# --- against the database -------------------------------------------------------------------------------


def ask(client: Any, root: Path, query: str, **options: Any) -> dict[str, Any]:
    response = client.post("/search", json={"checkout": str(root), "query": query, **options})
    assert response.status_code == 200, response.text
    return dict(response.json())


@pytest.mark.db
def test_rest_gives_the_short_layout_by_default_and_the_full_one_on_request(
    client: Any, make_checkout: Callable[..., Path]
) -> None:
    root = make_checkout()
    question = "A loan can be renewed twice unless another reader reserved the title"
    ask(client, root, question)  # the first search indexes; the second has nothing unusual to say of the index
    short, full = ask(client, root, question, preset="fast"), ask(client, root, question, preset="fast", detail="full")
    assert (short["detail"], full["detail"]) == ("short", "full")
    assert [(f["path"], f["line_start"]) for f in short["fragments"]] == [
        (f["path"], f["line_start"]) for f in full["fragments"][: len(short["fragments"])]]  # fmt: skip
    assert short["text"].splitlines()[0].startswith(f"# project {short['project']} · HEAD {short['head'][:8]} · ")
    assert short["text"].splitlines()[0].endswith(" matches") and not short["text"].splitlines()[1].startswith("#")
    assert full["text"].splitlines()[0].startswith(f"# project {full['project']} · checkout {root} · HEAD ")
    top = short["fragments"][0]
    assert (top["path"], top["heading_trail"]) == ("docs/lending.md", "Lending rules > Renewals")
    assert "renewed twice" in top["quote"] and not top["truncated"]
    assert all(f["quote"] == "" and not f["truncated"] for f in short["fragments"][2:])
    assert short["tokens"] < full["tokens"]
    # The sections of the same file on both sides of the first fragment, from the index; one that is among the
    # fragments already is not named a second time.
    listed = {(f["path"], f["line_start"]) for f in short["fragments"]}
    sides = {"before": "Lending rules > Loan period", "after": "Lending rules > Late returns"}
    near = [line for line in short["text"].splitlines() if line.startswith("# next to 1 — ")]
    for side, heading in sides.items():
        section = short[side]
        if section is None:
            assert any((p, n) in listed for p, n in (("docs/lending.md", 1), ("docs/lending.md", 15)))
            continue
        assert (section["path"], section["heading_trail"], section["quote"]) == ("docs/lending.md", heading, "")
        assert (section["path"], section["line_start"]) not in listed
        said = f"{side}: docs/lending.md:{section['line_start']}-{section['line_end']} · {heading.split(' > ')[1]}"
        assert len(near) == 1 and said in near[0]
    assert short["before"] or short["after"]
    assert full["before"] is None and full["after"] is None and "# next to 1" not in full["text"]
    assert client.post("/search", json={"checkout": str(root), "query": "q", "detail": "tiny"}).status_code == 422


@pytest.mark.db
def test_mcp_search_takes_the_detail_argument(client: Any, make_checkout: Callable[..., Path]) -> None:
    arguments = {"checkout": str(make_checkout()), "query": "How long can a reader keep a borrowed book?"}
    texts = []
    for extra in ({}, {"detail": "full"}):
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "memory_search", "arguments": {**arguments, **extra}}}  # fmt: skip
        texts.append(client.post("/mcp", json=message).json()["result"]["content"][0]["text"])
    assert texts[0].splitlines()[-1].startswith("# more: read path:lines for the full text")
    assert " · checkout " in texts[1].splitlines()[0] and " · checkout " not in texts[0].splitlines()[0]
