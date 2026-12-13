"""Evaluation harness. The questions belong to the project; the scoring lives here."""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

TOKEN_LINE = 1500
MEDIAN_MS_LINE = 2000.0
# With the reranker in the answer the line is the one it had to meet to become the default.
MEDIAN_MS_LINE_RERANKED = 3000.0


@dataclass(frozen=True)
class Line:
    """The pass line of one group of question kinds, as shares (numerator, denominator) of the group."""

    name: str
    kinds: tuple[str, ...]
    top5: tuple[int, int] | None  # None: reported, not judged
    top1: tuple[int, int] | None
    top3: tuple[int, int] | None = None
    found: tuple[int, int] | None = None  # anywhere in the answer, the lines after the fragments included


# The only place the pass line is defined. A group with no question in a project's set is skipped;
# a kind that belongs to no group is reported and not judged. For a no-answer question "top 1" means the
# engine said that it found nothing or only a weak match.
LINES = (
    Line("plain", ("words", "identifier", "wordform"), top5=(24, 28), top1=(16, 28)),
    Line("no answer", ("none",), top5=None, top1=(9, 10)),
    Line("cross-language", ("crosslang",), top5=(5, 10), top1=None),
    # A name looked up: its definition leads. A document question that names a symbol must not lose its
    # section to the code. A neighbour asked for ("what calls X") has to be in the answer, wherever it stands.
    Line("symbol", ("symbol",), top5=None, top1=None, top3=(1, 1)),
    Line("symbol in prose", ("symboldoc",), top5=(1, 1), top1=None),
    Line("neighbours", ("callers",), top5=None, top1=None, found=(1, 1)),
    Line("inexact symbol", ("symbolfuzzy",), top5=None, top1=None),
)


@dataclass(frozen=True)
class LineResult:
    line: Line
    total: int
    top5: int
    top1: int
    need5: int | None
    need1: int | None
    top3: int = 0
    found: int = 0
    need3: int | None = None
    need_found: int | None = None

    @property
    def met(self) -> bool:
        pairs = ((self.top5, self.need5), (self.top1, self.need1), (self.top3, self.need3),
                 (self.found, self.need_found))  # fmt: skip
        return all(need is None or got >= need for got, need in pairs)


def _need(total: int, share: tuple[int, int] | None) -> int | None:
    # Whole numbers only: 28 * (24 / 28) in floating point is a hair above 24 and would round up to 25.
    return None if share is None else -(-total * share[0] // share[1])


@dataclass(frozen=True)
class Question:
    q: str
    path: str | None  # None: the corpus has no answer and the engine should say so
    heading: str | None = None
    leg: str = ""
    kind: str = ""


@dataclass(frozen=True)
class Result:
    question: Question
    rank: int | None
    tokens: int
    ms: float


@dataclass
class Summary:
    total: int
    top5: int
    top1: int
    max_tokens: int
    median_tokens: float
    median_ms: float
    by_kind: dict[str, tuple[int, int, int]] = field(default_factory=dict)  # kind -> (total, top5, top1)
    lines: list[LineResult] = field(default_factory=list)
    passed: bool = False
    median_line: float = MEDIAN_MS_LINE


def parse_questions(data: Any) -> list[Question]:
    items = data.get("questions") if isinstance(data, Mapping) else data
    if not isinstance(items, list) or not items:
        raise ValueError("the questions file needs a non-empty `questions` list")
    out: list[Question] = []
    for n, item in enumerate(items, start=1):
        if not isinstance(item, Mapping) or not item.get("q"):
            raise ValueError(f"question {n}: `q` is required")
        path = item.get("path")
        if not path and item.get("expect") != "none":
            raise ValueError(f"question {n}: give `path` (and `heading`) or `expect: none`")
        out.append(
            Question(
                q=str(item["q"]),
                path=str(path) if path else None,
                heading=str(item["heading"]) if item.get("heading") else None,
                leg=str(item.get("leg", "")),
                kind=str(item.get("kind", "")),
            )
        )
    return out


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def rank_of(
    question: Question,
    fragments: Sequence[Mapping[str, Any]],
    weak: bool,
    related: Sequence[Mapping[str, Any]] = (),
) -> int | None:
    """1-based position of the expected section; for a no-answer question, 1 when the engine says so.

    The lines an answer lists after its fragments (`related`) are read after them: the first such line
    stands one place below the last fragment.
    """
    if question.path is None:
        return 1 if weak or not fragments else None
    for n, fragment in enumerate([*fragments, *related], start=1):
        if fragment["path"] != question.path:
            continue
        if question.heading is None or _norm(question.heading) in _norm(fragment["heading_trail"]):
            return n
    return None


def summarise(results: Sequence[Result], *, reranked: bool = False) -> Summary:
    total = len(results)
    top5 = sum(1 for r in results if r.rank is not None and r.rank <= 5)
    top1 = sum(1 for r in results if r.rank == 1)
    summary = Summary(
        total=total,
        top5=top5,
        top1=top1,
        max_tokens=max((r.tokens for r in results), default=0),
        median_tokens=statistics.median(r.tokens for r in results) if results else 0,
        median_ms=statistics.median(r.ms for r in results) if results else 0.0,
        median_line=MEDIAN_MS_LINE_RERANKED if reranked else MEDIAN_MS_LINE,
    )
    for r in results:
        kind = r.question.kind or "other"
        t, a, b = summary.by_kind.get(kind, (0, 0, 0))
        summary.by_kind[kind] = (t + 1, a + (r.rank is not None and r.rank <= 5), b + (r.rank == 1))
    for line in LINES:
        ranks = [r.rank for r in results if (r.question.kind or "other") in line.kinds]
        if not ranks:
            continue
        n = len(ranks)
        within = {top: sum(1 for rank in ranks if rank is not None and rank <= top) for top in (5, 1, 3)}
        found = sum(1 for rank in ranks if rank is not None)
        summary.lines.append(LineResult(line, n, within[5], within[1], _need(n, line.top5), _need(n, line.top1),
                                        within[3], found, _need(n, line.top3), _need(n, line.found)))  # fmt: skip
    summary.passed = (
        total > 0
        and all(result.met for result in summary.lines)
        and summary.max_tokens <= TOKEN_LINE
        and summary.median_ms <= summary.median_line
    )
    return summary
