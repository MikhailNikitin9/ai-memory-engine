from __future__ import annotations

import pytest

from memory_engine.domain.config import LEGS, preset, with_options
from memory_engine.domain.models import Answer, Checkout, FusedHit, Hit, Scope, SyncReport, commits_differ
from memory_engine.pipeline import context, evaluation, identifiers
from memory_engine.pipeline.fusion import rrf
from memory_engine.pipeline.search import search
from memory_engine.pipeline.tokens import estimate_tokens


def hit(n: int, leg: str = "fulltext", text: str = "text", match: float = 1.0, path: str = "a.md") -> Hit:
    return Hit(chunk_id=n, path=path, line_start=n, line_end=n + 5, heading_trail=f"Doc > S{n}", text=text,
               status="current", leg=leg, score=1.0, match=match)  # fmt: skip


def test_identifier_rules() -> None:
    text = "QueryConfig uses memory_notes and TASK-278 in docs/PLAN.md; full-text search is an API. v2 x1"
    assert [t for t, _ in identifiers.extract(text)] == [
        "docs/plan.md", "memory_notes", "queryconfig", "task-278",
    ]  # fmt: skip
    assert identifiers.query_tokens("where is QueryConfg and queryconfg used?") == ["queryconfg"]
    assert identifiers.query_tokens("plain words only") == []
    assert identifiers.query_tokens("loansched") == ["loansched"]


def test_names_a_question_may_mean_and_how_far_a_typo_may_be() -> None:
    asked = identifiers.asked_names("how does loans.renew_loan() use LoanSchedular, docs/a_b.md, TASK-12 and jobs")
    assert asked == [("loans.renew_loan", "renew_loan"), ("LoanSchedular", "LoanSchedular")]
    assert identifiers.asked_names("loansched") == [] and identifiers.asked_names("a.py") == []
    assert [identifiers.max_edits(n) for n in (2, 3, 5, 6, 40)] == [0, 1, 1, 2, 2]
    assert identifiers.edit_distance("renew_loan", "renew_loan") == 0
    assert identifiers.edit_distance("renew_laon", "renew_loan") == 1  # two neighbours swapped
    assert identifiers.edit_distance("renw_loan", "renew_loans") == 2
    assert identifiers.edit_distance("", "abc") == 3 and identifiers.edit_distance("kitten", "sitting") == 3


def test_token_estimate_is_on_the_high_side() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 35) == 10
    assert estimate_tokens("я" * 10) == 5


def test_rrf_rewards_agreement_between_legs() -> None:
    fused = rrf({"fulltext": [hit(1), hit(2), hit(3)], "exact": [hit(3), hit(4)]}, {}, k=60)
    assert fused[0].hit.chunk_id == 3 and fused[0].legs == ("fulltext", "exact")
    assert fused[0].score == pytest.approx(1 / 63 + 1 / 61)
    assert [f.hit.chunk_id for f in fused[1:]] == [1, 2, 4]


def test_rrf_weights() -> None:
    fused = rrf({"fulltext": [hit(1)], "exact": [hit(2)]}, {"exact": 2.0}, k=60)
    assert fused[0].hit.chunk_id == 2


def test_presets() -> None:
    assert preset("fast").enabled() == ["fulltext", "exact"]
    assert not preset("fast").rerank
    assert preset("default").enabled() == list(LEGS) and preset("default").rerank
    assert (preset("default").rerank_top, preset("default").rerank_tokens) == (10, 256)
    assert preset("deep").rerank and (preset("deep").rerank_top, preset("deep").rerank_tokens) == (20, 256)
    assert preset().rerank_min == 0.5
    assert all(leg.k == 20 for leg in preset().legs.values())
    assert preset().rrf_k == 60 and preset().token_budget == 1500
    assert with_options(preset(), history=True, in_="docs/").in_ == "docs/"
    with pytest.raises(ValueError):
        preset("turbo")


def _answer(weak: bool = False) -> Answer:
    return Answer(project="p", checkout="/tmp/p", head="abc", query="loan period reader", preset="fast",
                  files_reindexed=0, files_seen=3, index_ms=1.0, leg_ms={"fulltext": 2.0}, missing={},
                  weak=weak)  # fmt: skip


@pytest.mark.parametrize("budget", [1500, 600, 200, 100])
def test_answer_stays_within_the_token_budget(budget: int) -> None:
    long_text = "## Heading\n" + "A reader keeps the loan for a period of days. Длинный русский текст. " * 60
    hits = [FusedHit(hit(n, text=long_text, path=f"docs/some/long/path/file-{n}.md"), 1.0 / n, ("fulltext",))
            for n in range(1, 31)]  # fmt: skip
    answer = context.build(_answer(), hits, with_options(preset("fast"), token_budget=budget, detail="full"))
    assert answer.tokens == estimate_tokens(answer.text) <= budget
    assert len(answer.fragments) <= 10
    assert all(f.truncated == (f.quote.endswith("]") or f.quote.endswith("…")) for f in answer.fragments)
    if budget >= 600:
        assert all(f.truncated for f in answer.fragments)
    if budget >= 200:
        assert answer.fragments
    else:
        assert "token budget is too small" in answer.text or answer.fragments
    if budget == 1500:
        assert len(answer.fragments) >= 5 and all(f.quote for f in answer.fragments)


def test_header_names_what_is_missing_and_weak() -> None:
    answer = _answer(weak=True)
    answer.missing = {"semantic": "no embedding model installed"}
    context.build(answer, [FusedHit(hit(1), 1.0, ("fulltext",))], with_options(preset("fast"), detail="full"))
    assert "not available: semantic (no embedding model installed)" in answer.text
    assert "weak match" in answer.text and "HEAD abc" in answer.text and "0 of 3 files re-indexed" in answer.text
    empty = context.build(_answer(weak=True), [], preset("fast"))
    assert "no match" in empty.text and empty.fragments == []


def test_weak_answer_quotes_its_first_fragment_like_any_other() -> None:
    text = "## Heading\n" + "A reader keeps the loan for a period of days. " * 60
    hits = [FusedHit(hit(n, text=text), 1.0 / n, ("semantic",)) for n in range(1, 9)]
    weak = context.build(_answer(weak=True), hits, preset())
    sure = context.build(_answer(), hits, with_options(preset(), detail="full"))
    assert "weak match" in weak.text and len(weak.fragments) == context.WEAK_FRAGMENTS
    assert weak.fragments[0].quote == sure.fragments[0].quote
    assert context.LEAD_QUOTE_CHARS - 50 < len(weak.fragments[0].quote) <= context.LEAD_QUOTE_CHARS
    assert all(len(f.quote) <= context.WEAK_QUOTE_CHARS and f.truncated for f in weak.fragments[1:])
    tight = context.build(_answer(weak=True), hits, with_options(preset(), token_budget=150))
    assert tight.tokens <= 150 and "weak match" in tight.text
    assert len(tight.fragments[0].quote) < context.LEAD_QUOTE_CHARS


def test_quote_starts_at_the_line_that_answers() -> None:
    text = "## Loan period\n\nIntro line about nothing.\nA reader keeps a book for 21 days.\nTail."
    asked = "how long does a reader keep a book"
    assert context.quote(hit(1, text=text), asked, 200) == ("A reader keeps a book for 21 days. Tail.", False)
    assert context.quote(hit(1, text=text), "reader", 0) == ("", False)


def test_cut_quote_says_so_and_where_the_rest_is() -> None:
    lines = ["## Checklist", ""] + [f"- step {n} of the release checklist, with its reason" for n in range(1, 31)]
    section = Hit(chunk_id=1, path="docs/release.md", line_start=100, line_end=131, heading_trail="Release",
                  text="\n".join(lines), status="current", leg="fulltext", score=1.0)  # fmt: skip
    said, cut = context.quote(section, "release checklist", 200)
    # Line 102 is step 1, 50 characters a step, the mark has its share of the 200: the cut falls in step 3.
    assert cut and said.endswith(" … [cut at line 105; rest to line 131]")
    assert said.startswith("- step 1 of the release") and len(said) <= 200
    for limit in range(1, 1550):
        said, cut = context.quote(section, "release checklist", limit)
        assert len(said) <= limit and cut == (said.endswith("]") or said.endswith("…"))
        assert ("[cut at line" in said) == (limit >= 75)  # below that the mark would take over half the quote
    assert context.quote(section, "release checklist", 1550) == (" ".join(lines[2:]), False)
    # Cut inside the last line: the rest is that one line.
    two = Hit(chunk_id=2, path="a.md", line_start=7, line_end=8, heading_trail="", text="short\n" + "word " * 100,
              status="current", leg="fulltext", score=1.0)  # fmt: skip
    assert context.quote(two, "short", 200)[0].endswith("word … [cut at line 8; rest to line 8]")

    # A text that is not its lines one for one (a code location) cannot name the line: it says how much is shown.
    code = Hit(chunk_id=-7, path="src/a.py", line_start=7, line_end=7, heading_trail="f()",
               text="first line\n" + "word " * 100, status="current", leg="graph", score=1.0)  # fmt: skip
    said, cut = context.quote(code, "word", 200)
    assert cut and len(said) <= 200 and said.endswith(" … [cut, about 31 % shown; all in line 7]")
    said, cut = context.quote(code, "word", 30)  # too short for the mark: the bare ellipsis, still reported as cut
    assert cut and said.endswith("…") and "[cut" not in said and 0 < len(said) <= 31


def test_fragment_says_whether_its_quote_was_cut() -> None:
    long_text = "## Heading\n" + "A reader keeps the loan for a period of days. " * 60
    hits = [FusedHit(hit(1, text=long_text), 1.0, ("fulltext",)),
            FusedHit(hit(2, text="A short section."), 0.5, ("fulltext",))]  # fmt: skip
    answer = context.build(_answer(), hits, with_options(preset("fast"), detail="full"))
    assert [f.truncated for f in answer.fragments] == [True, False]
    assert " … [cut, about 16 % shown; all in lines 1-6]" in answer.text.splitlines()[-3]
    assert answer.text.splitlines()[-1] == "   A short section."  # an uncut fragment is rendered as before


def test_commits_are_compared_by_a_safe_prefix() -> None:
    full = "c5430086dd2e0123456789abcdef0123456789ab"
    assert commits_differ(full, full) is False and commits_differ(full[:12], full) is False
    assert commits_differ(full, full[:7].upper()) is False
    assert commits_differ(full[:12], "396ec5cb") is True and commits_differ("396ec5cb", full) is True
    assert commits_differ(full[:6], full) is None  # too short to tell
    assert commits_differ(None, full) is None and commits_differ(full, "") is None


def test_header_says_when_the_graph_is_not_at_head() -> None:
    def header(commit: str, head: str = "396ec5cb") -> tuple[str, Answer]:
        scope = Scope(Checkout(1, 1, "p", "/tmp/p", head))
        report = SyncReport(3, 0, 0, 5.0, graph="2026-01-02 03:04", graph_commit=commit)
        answer = search("q", scope, with_options(preset("fast"), detail="full"),
                        {"fulltext": FakeRetriever("fulltext", [hit(1)])}, {}, report)  # fmt: skip
        return answer.text.splitlines()[1], answer

    line, answer = header("c5430086dd2e")
    assert line.endswith(" · graph of 2026-01-02 03:04, built at commit c5430086 — not the current HEAD 396ec5cb: "
                         "code links may be outdated")  # fmt: skip
    assert (answer.graph_commit, answer.graph_stale) == ("c5430086dd2e", True)
    line, answer = header("396ec5cb0123456789abcdef0123456789abcdef")
    assert line.endswith(" · graph of 2026-01-02 03:04") and answer.graph_stale is False  # as before
    line, answer = header("")
    assert line.endswith(" · graph of 2026-01-02 03:04, built at an unknown commit")
    assert (answer.graph_commit, answer.graph_stale) == ("", None)
    line, answer = header("c5430086dd2e", head="")
    assert line.endswith(", built at commit c5430086 — the checkout has no HEAD to compare it with")
    assert answer.graph_stale is None
    # No graph: nothing about it, whatever the report carries.
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "396ec5cb"))
    plain = search("q", scope, preset("fast"), {}, {}, SyncReport(3, 0, 0, 5.0, graph_commit="c5430086dd2e"))
    assert "graph of" not in plain.text and (plain.graph_commit, plain.graph_stale) == ("", None)


class FakeRetriever:
    def __init__(self, name: str, hits: list[Hit]) -> None:
        self.name, self.hits = name, hits

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        return self.hits[:k]


def test_search_names_legs_that_did_not_run() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
    report = SyncReport(3, 1, 0, 5.0)
    retrievers = {"fulltext": FakeRetriever("fulltext", [hit(1, match=0.9)])}
    answer = search("q", scope, preset("deep"), retrievers, {"semantic": "no model"}, report)
    assert set(answer.missing) == {"exact", "semantic", "graph", "rerank"}
    assert answer.missing["semantic"] == "no model" and not answer.weak
    assert list(answer.leg_ms) == ["fulltext"] and answer.files_reindexed == 1
    weak = search("q", scope, preset("fast"), {"fulltext": FakeRetriever("fulltext", [hit(1, match=0.2)])},
                  {}, report)  # fmt: skip
    assert weak.weak and "weak match" in weak.text


def test_word_leg_without_signal_does_not_vote() -> None:
    scope = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
    report = SyncReport(3, 0, 0, 5.0)
    noise = FakeRetriever("fulltext", [hit(n, match=0.2) for n in (1, 2, 3)])
    exact = FakeRetriever("exact", [hit(7, leg="exact", match=1.0)])
    meaning = FakeRetriever("semantic", [hit(n, leg="semantic", match=0.0) for n in (5, 3, 6)])

    # The weak word leg is left out and named; the leg with a signal and the meaning leg decide the order.
    answer = search("q", scope, preset(), {"fulltext": noise, "exact": exact, "semantic": meaning}, {}, report)
    assert [f.line_start for f in answer.fragments] == [5, 7, 3, 6]
    assert all("fulltext" not in f.legs for f in answer.fragments)
    assert set(answer.left_out) == {"fulltext"} and not answer.weak
    assert "# left out of the ranking: fulltext (its best hit covers 20% of" in answer.text
    assert "fulltext" in answer.leg_ms and set(answer.missing) == {"graph", "rerank"}

    # Every word leg weak: the meaning leg alone ranks, and the weak notice keeps its own rule.
    answer = search("q", scope, preset(), {"fulltext": noise, "semantic": meaning}, {}, report)
    assert [f.line_start for f in answer.fragments] == [5, 3, 6] and answer.weak
    assert "left out of the ranking: fulltext" in answer.text and "weak match" in answer.text
    assert set(answer.missing) == {"exact", "graph", "rerank"}

    # A word leg with a signal votes as before, and nothing is said.
    good = FakeRetriever("fulltext", [hit(n, match=0.9) for n in (1, 2, 3)])
    answer = search("q", scope, preset(), {"fulltext": good, "semantic": meaning}, {}, report)
    assert answer.fragments[0].line_start == 3 and answer.fragments[0].legs == ("fulltext", "semantic")
    assert not answer.left_out and "left out" not in answer.text

    # Nothing else found anything: the weak leg's hits are still the answer, as before.
    for retrievers in ({"fulltext": noise}, {"fulltext": noise, "semantic": FakeRetriever("semantic", [])}):
        answer = search("q", scope, preset(), retrievers, {}, report)
        assert [f.line_start for f in answer.fragments] == [1, 2, 3] and answer.weak
        assert not answer.left_out and "left out" not in answer.text


def test_evaluation_ranks_and_pass_line() -> None:
    questions = evaluation.parse_questions({"questions": [
        {"q": "a", "path": "docs/a.md", "heading": "Loan  period", "leg": "fulltext", "kind": "words"},
        {"q": "b", "expect": "none", "kind": "none"},
    ]})  # fmt: skip
    fragments = [{"path": "docs/b.md", "heading_trail": "Doc > Loan period"},
                 {"path": "docs/a.md", "heading_trail": "Doc > Other"},
                 {"path": "docs/a.md", "heading_trail": "Doc > loan period"}]  # fmt: skip
    assert evaluation.rank_of(questions[0], fragments, False) == 3
    assert evaluation.rank_of(questions[0], fragments[:2], False) is None
    assert evaluation.rank_of(questions[1], fragments, True) == 1
    assert evaluation.rank_of(questions[1], fragments, False) is None
    assert evaluation.rank_of(questions[1], [], False) == 1
    with pytest.raises(ValueError):
        evaluation.parse_questions({"questions": [{"q": "no expectation"}]})

    q = questions[0]
    good = [evaluation.Result(q, 1, 900, 50.0)] * 18 + [evaluation.Result(q, 4, 900, 50.0)] * 8
    good += [evaluation.Result(q, None, 900, 50.0)] * 4
    summary = evaluation.summarise(good)
    assert (summary.total, summary.top5, summary.top1, summary.passed) == (30, 26, 18, True)
    assert summary.by_kind == {"words": (30, 26, 18)}
    assert not evaluation.summarise(good[:-1] + [evaluation.Result(q, None, 1501, 50.0)]).passed
    assert not evaluation.summarise([evaluation.Result(q, 1, 900, 2500.0)] * 30).passed
    # With the reranker in the answer the time line is 3 s.
    assert evaluation.summarise([evaluation.Result(q, 1, 900, 2500.0)] * 30, reranked=True).passed
    assert not evaluation.summarise([evaluation.Result(q, 1, 900, 3500.0)] * 30, reranked=True).passed


def test_rerank_can_be_switched_off_per_request() -> None:
    from memory_engine.domain.config import preset, with_options

    assert preset("default").rerank
    off = with_options(preset("default"), rerank=False)
    assert not off.rerank and off.enabled() == preset("default").enabled()
    assert with_options(preset("default")).rerank
