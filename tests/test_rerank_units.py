"""The reranker without a model: the pipeline step, the answer header, the adapter, the setup check."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from conftest import FIXTURES
from memory_engine.adapters.llamacpp import check
from memory_engine.adapters.llamacpp.reranker import LlamaReranker
from memory_engine.adapters.llamacpp.server import ModelServer
from memory_engine.domain.config import QueryConfig, preset, with_options
from memory_engine.domain.models import Answer, Checkout, Hit, Scope, SyncReport
from memory_engine.errors import LegUnavailable
from memory_engine.pipeline.context import WEAK_FRAGMENTS, WEAK_QUOTE_CHARS
from memory_engine.pipeline.search import match_state, search
from memory_engine.pipeline.tokens import cut_to_tokens, estimate_tokens

SCOPE = Scope(Checkout(1, 1, "p", "/tmp/p", "abc"))
REPORT = SyncReport(1, 0, 0, 1.0)
FAKE_SERVER = FIXTURES / "bin" / "fake_model_server.py"


def hit(n: int, text: str) -> Hit:
    return Hit(chunk_id=n, path="a.md", line_start=n, line_end=n + 5, heading_trail=f"Doc > S{n}", text=text,
               status="current", leg="fulltext", score=1.0, match=1.0)  # fmt: skip


def _not_available(text: str) -> str:
    return next((line for line in text.splitlines() if line.startswith("# not available: ")), "")


class Leg:
    name = "fulltext"

    def __init__(self, hits: list[Hit]) -> None:
        self.hits = hits

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        return self.hits[:k]


class FakeReranker:
    """Scores a candidate by the number at the end of its text; `broken` makes it fail like a missing model."""

    id = "fake-reranker"

    def __init__(self, broken: str | None = None) -> None:
        self.broken = broken
        self.seen: list[str] = []

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if self.broken:
            raise LegUnavailable(self.broken)
        self.seen = list(texts)
        return [float(t.rsplit(" ", 1)[1]) for t in texts]


def test_rerank_reorders_the_first_candidates_and_the_answer_says_so() -> None:
    hits = [hit(n, f"section {n / 100}") for n in range(1, 31)]
    reranker = FakeReranker()
    answer = search("q", SCOPE, with_options(preset("deep"), detail="full"), {"fulltext": Leg(hits)}, {}, REPORT,
                    reranker=reranker)  # fmt: skip
    # The first 20 of the legs' order are scored; the best of them comes first, the 21st stays behind them.
    assert len(reranker.seen) == 20 and reranker.seen[0].startswith("Doc > S1\n")
    assert [f.line_start for f in answer.fragments[:3]] == [20, 19, 18]
    assert answer.reranked == 20 and answer.rerank_best == pytest.approx(0.2) and "rerank" not in answer.missing
    assert "# reranked: the first 20 candidates, by fake-reranker (" in answer.text


def test_rerank_is_on_by_default_and_off_in_the_fast_preset() -> None:
    hits = [hit(n, f"section {n / 100}") for n in range(1, 31)]
    reranker = FakeReranker()
    answer = search("q", SCOPE, preset(), {"fulltext": Leg(hits)}, {}, REPORT, reranker=reranker)
    assert len(reranker.seen) == answer.reranked == 10 and answer.fragments[0].line_start == 10
    reranker = FakeReranker()
    answer = search("q", SCOPE, preset("fast"), {"fulltext": Leg([hit(1, "a 0.1"), hit(2, "b 0.9")])}, {}, REPORT,
                    reranker=reranker)  # fmt: skip
    assert reranker.seen == [] and answer.reranked == 0 and "reranked" not in answer.text
    assert [f.line_start for f in answer.fragments] == [1, 2]
    assert "rerank" not in answer.missing and "rerank" not in answer.text


def test_a_low_best_score_of_the_reranker_marks_the_answer_weak() -> None:
    notice = "# weak match:"
    # The word leg is sure (match 1.0), the reranker is not: the notice appears and the fragments stay.
    unsure = search("q", SCOPE, preset(), {"fulltext": Leg([hit(1, "a 0.1"), hit(2, "b 0.49")])}, {}, REPORT,
                    reranker=FakeReranker())  # fmt: skip
    assert unsure.weak and notice in unsure.text and [f.line_start for f in unsure.fragments] == [2, 1]
    sure = search("q", SCOPE, preset(), {"fulltext": Leg([hit(1, "a 0.1"), hit(2, "b 0.5")])}, {}, REPORT,
                  reranker=FakeReranker())  # fmt: skip
    assert not sure.weak and notice not in sure.text
    # A reranker that did not run decides nothing.
    for cfg in (preset("fast"), preset()):
        broken = FakeReranker("down") if cfg.rerank else FakeReranker()
        plain = search("q", SCOPE, cfg, {"fulltext": Leg([hit(1, "a 0.1")])}, {}, REPORT, reranker=broken)
        assert plain.rerank_best is None and not plain.weak


def low(n: int, score: str, lines: int = 12) -> Hit:
    """A section the question's words do not cover (match 0.2), long enough for a quote to be cut."""
    text = "\n".join(["The reader returns the book to the desk."] * lines + [f"scored {score}"])
    return Hit(chunk_id=n, path="docs/a.md", line_start=n, line_end=n + lines, heading_trail=f"Doc > S{n}",
               text=text, status="current", leg="fulltext", score=1.0, match=0.2)  # fmt: skip


NOTHING_FOUND, NEAREST, MEANING_LINE = "# nothing found:", "Nearest, not an answer:", "# matched by meaning"
WEAK_LINE = "# weak match:"


def test_four_match_states_from_the_words_rule_and_the_reranker() -> None:
    assert [match_state(w, best, 0.5) for w in (True, False) for best in (0.49, 0.5, None)] == [
        "none", "meaning", "weak", "weak", "sure", "sure"]  # fmt: skip

    def ask(hits: list[Hit], cfg: QueryConfig | None = None) -> Answer:
        return search("reader desk", SCOPE, cfg or preset(), {"fulltext": Leg(hits)}, {}, REPORT,
                      reranker=FakeReranker())  # fmt: skip

    sure = ask([hit(1, "a 0.9"), hit(2, "b 0.2")])
    assert (sure.match, sure.weak) == ("sure", False)
    weak = ask([hit(1, "a 0.4"), hit(2, "b 0.2")])
    assert (weak.match, weak.weak) == ("weak", True) and WEAK_LINE in weak.text
    for said in (sure, weak):
        assert not any(mark in said.text for mark in (NOTHING_FOUND, NEAREST, MEANING_LINE))
    assert WEAK_LINE not in sure.text


def test_nothing_found_names_the_nearest_sections_and_quotes_none() -> None:
    answer = search("reader desk", SCOPE, preset(), {"fulltext": Leg([low(n, f"0.{n}") for n in range(1, 5)])},
                    {}, REPORT, reranker=FakeReranker())  # fmt: skip
    assert (answer.match, answer.weak, answer.rerank_best) == ("none", True, pytest.approx(0.4))
    body = answer.text.splitlines()
    at = next(i for i, line in enumerate(body) if line.startswith(NOTHING_FOUND))
    # Best first, three at most, a path with lines and its last heading each — and not a word of the sections.
    assert body[at].endswith("Nearest, not an answer:")
    assert body[at + 1 :] == ["- docs/a.md:4-16 · S4", "- docs/a.md:3-15 · S3", "- docs/a.md:2-14 · S2"]
    assert "returns the book" not in answer.text and WEAK_LINE not in answer.text
    assert [f.quote for f in answer.fragments] == ["", "", ""] and not any(f.truncated for f in answer.fragments)
    assert answer.tokens < 200


def test_matched_by_meaning_is_a_normal_answer_with_one_line_more() -> None:
    hits = [low(n, f"0.{n + 4}") for n in range(1, 8)]
    answer = search("reader desk", SCOPE, with_options(preset(), detail="full"), {"fulltext": Leg(hits)}, {}, REPORT,
                    reranker=FakeReranker())  # fmt: skip
    assert (answer.match, answer.weak) == ("meaning", False)
    assert MEANING_LINE in answer.text and WEAK_LINE not in answer.text and NOTHING_FOUND not in answer.text
    # Quoted like a sure match: more fragments than a weak answer shows, none cut to a weak answer's length.
    assert len(answer.fragments) == 7 > WEAK_FRAGMENTS
    assert all(len(f.quote) > WEAK_QUOTE_CHARS for f in answer.fragments)


def test_without_a_reranker_the_words_rule_alone_says_weak() -> None:
    hits = [low(n, "0.9") for n in range(1, 8)]
    for cfg, reranker in ((preset("fast"), FakeReranker()), (with_options(preset(), rerank=False), FakeReranker()),
                          (preset(), FakeReranker("down")), (preset(), None)):  # fmt: skip
        answer = search("reader desk", SCOPE, cfg, {"fulltext": Leg(hits)}, {}, REPORT, reranker=reranker)
        assert answer.rerank_best is None and (answer.match, answer.weak) == ("weak", True)
        assert WEAK_LINE in answer.text and len(answer.fragments) == WEAK_FRAGMENTS
        assert answer.fragments[0].quote and MEANING_LINE not in answer.text and NOTHING_FOUND not in answer.text
        assert search("reader desk", SCOPE, cfg, {"fulltext": Leg([hit(1, "a 0.1")])}, {}, REPORT,
                      reranker=reranker).match == "sure"  # fmt: skip


def test_a_reranker_that_cannot_run_is_named_and_the_order_stays() -> None:
    legs = {"fulltext": Leg([hit(1, "a 0.1"), hit(2, "b 0.9")])}
    answer = search("q", SCOPE, preset("deep"), legs, {}, REPORT, reranker=FakeReranker("no reranker installed"))
    assert answer.missing["rerank"] == "no reranker installed" and answer.reranked == 0
    assert "not available:" in answer.text and "rerank (no reranker installed)" in answer.text
    assert [f.line_start for f in answer.fragments] == [1, 2]
    absent = search("q", SCOPE, preset("deep"), legs, {"rerank": "none here"}, REPORT)
    assert absent.missing["rerank"] == "none here"
    # The same by default: the answer of the legs is given, and its header says what did not run.
    plain = search("q", SCOPE, preset(), legs, {}, REPORT, reranker=FakeReranker("the model server did not start"))
    assert "rerank (the model server did not start)" in _not_available(plain.text)
    assert [f.line_start for f in plain.fragments] == [1, 2] and not plain.weak


def test_a_model_server_that_fails_gives_the_answer_of_the_legs(tmp_path: Path) -> None:
    legs = {"fulltext": Leg([hit(1, "a 0.1"), hit(2, "b 0.9")])}
    # Not installed (no binary, no model file); a server that exits at once; one that drops the answer half-way.
    commands = [None, [sys.executable, "-c", "raise SystemExit(1)"],
                [sys.executable, str(FAKE_SERVER), "--drop-rerank", "--port"]]  # fmt: skip
    for command in commands:
        reranker = LlamaReranker(tmp_path)
        if command is not None:
            reranker.server = ModelServer(lambda port, c=command: [*c, str(port)] if c[-1] == "--port" else c,
                                          idle_seconds=30, start_timeout=20)  # fmt: skip
        try:
            answer = search("q", SCOPE, preset(), legs, {}, REPORT, reranker=reranker)
        finally:
            reranker.close()
        assert answer.reranked == 0 and answer.rerank_best is None and not answer.weak
        assert "rerank (" in _not_available(answer.text) and "reranked" not in answer.text
        assert [f.line_start for f in answer.fragments] == [1, 2]


def test_candidates_are_cut_to_the_token_limit() -> None:
    for text in ("word " * 400, "слово " * 400):
        cut = cut_to_tokens(text, 256)
        assert text.startswith(cut) and 250 <= estimate_tokens(cut) <= 257
    assert cut_to_tokens("short", 256) == "short"
    hits = [hit(1, "long " * 2000 + "0.5")]
    reranker = FakeReranker()
    with pytest.raises(ValueError):  # the number at the end was cut away: the reranker never saw the whole text
        search("q", SCOPE, preset("deep"), {"fulltext": Leg(hits)}, {}, REPORT, reranker=reranker)
    assert estimate_tokens(reranker.seen[0]) <= 257


def test_reranker_without_installed_model_or_token_never_starts(tmp_path: Path) -> None:
    reranker = LlamaReranker(tmp_path)
    assert not reranker.installed() and reranker.id == "qwen3-reranker-0.6b@a02f48bb4f05:Q8_0"
    with pytest.raises(LegUnavailable, match="mem setup"):
        reranker.score("anything", ["text"])
    assert reranker.score("anything", []) == []
    # Installed, but no token file: it refuses, as the embedding server does.
    binary = tmp_path / "llama.cpp" / "b12977" / "llama-server"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    model = tmp_path / "models" / reranker.model.file
    model.parent.mkdir()
    model.write_text("")
    with pytest.raises(LegUnavailable, match="never starts without a key"):
        reranker.score("anything", ["text"])
    (tmp_path / "token").write_text("secret\n")
    command = reranker._command(1234)
    assert "--reranking" in command and "--offline" in command and command[command.index("--host") + 1] == "127.0.0.1"
    assert command[-2:] == ["--api-key-file", str(tmp_path / "token")]


def test_reranker_scores_come_back_in_the_order_of_the_texts(tmp_path: Path) -> None:
    reranker = LlamaReranker(tmp_path)
    reranker.server = ModelServer(lambda port: [sys.executable, str(FAKE_SERVER), "--port", str(port)],
                                  idle_seconds=30)  # fmt: skip
    try:
        assert not reranker.server.running  # nothing starts before the first question that asks for it
        assert reranker.score("loan period", ["fees", "the loan period", "a loan"]) == [0.0, 1.0, 0.5]
        rows = check.rerank_check(reranker)
        assert [relevant for _, _, relevant in rows] == [True, False, False, True]
    finally:
        reranker.close()
    assert check.rerank_right(0.99, True) and check.rerank_right(0.01, False)
    assert not check.rerank_right(0.5, True) and not check.rerank_right(0.5, False)
