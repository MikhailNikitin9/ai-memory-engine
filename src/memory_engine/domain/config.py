"""Query and project configuration. No I/O: loading `memory.toml` lives in the adapters."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

LEGS = ("fulltext", "exact", "semantic", "graph")
WORD_LEGS = ("fulltext", "exact")
GRAPH_LEG = "graph"
# Layout of the answer: two generous quotes and addresses, or a quote for every fragment.
SHORT, FULL = "short", "full"


@dataclass(frozen=True)
class Leg:
    on: bool = True
    k: int = 20
    weight: float = 1.0


@dataclass(frozen=True)
class QueryConfig:
    preset: str = "default"
    legs: dict[str, Leg] = field(default_factory=lambda: {name: Leg() for name in LEGS})
    rrf_k: int = 60
    rerank: bool = True
    rerank_top: int = 10
    rerank_tokens: int = 256
    # The reranker's score is its probability of "yes, this answers the question"; when its best candidate
    # is below the midpoint of that scale, the answer says the match is weak.
    rerank_min: float = 0.5
    min_fragments: int = 5
    max_fragments: int = 10
    token_budget: int = 1500
    # Session notes shown after the fragments, at most; they share the token budget.
    max_notes: int = 3
    # Below this share of the question accounted for by the best hit, the answer says the match is weak.
    min_match: float = 0.5
    history: bool = False
    in_: str | None = None
    detail: str = SHORT

    def enabled(self) -> list[str]:
        return [name for name in LEGS if self.legs[name].on]

    def to_json(self) -> dict[str, Any]:
        return {
            "preset": self.preset,
            "legs": {n: {"on": leg.on, "k": leg.k, "weight": leg.weight} for n, leg in self.legs.items()},
            "rrf_k": self.rrf_k,
            "rerank": self.rerank,
            "token_budget": self.token_budget,
            "history": self.history,
            "in": self.in_,
            "detail": self.detail,
        }


def preset(name: str = "default") -> QueryConfig:
    if name == "fast":
        legs = {n: Leg(on=n in WORD_LEGS) for n in LEGS}
        return QueryConfig(preset="fast", legs=legs, rerank=False)
    if name == "default":
        return QueryConfig(preset="default")
    if name == "deep":
        return QueryConfig(preset="deep", rerank_top=20)
    raise ValueError(f"unknown preset {name!r}; use fast, default or deep")


def with_options(cfg: QueryConfig, *, history: bool | None = None, in_: str | None = None,
                 token_budget: int | None = None, rerank: bool | None = None,
                 detail: str | None = None) -> QueryConfig:
    out = cfg
    if history is not None:
        out = replace(out, history=history)
    if in_:
        out = replace(out, in_=in_)
    if token_budget is not None:
        out = replace(out, token_budget=token_budget)
    if rerank is not None:
        out = replace(out, rerank=rerank)
    if detail is not None:
        if detail not in (SHORT, FULL):
            raise ValueError(f"unknown detail {detail!r}; use short or full")
        out = replace(out, detail=detail)
    return out


@dataclass(frozen=True)
class ProjectConfig:
    """The content of a project's `memory.toml` — the only place with project facts."""

    name: str
    roots: tuple[str, ...] = (".",)
    exclude: tuple[str, ...] = ()
    history: tuple[str, ...] = ()
    never: tuple[str, ...] = ()
    graph_path: str | None = None
    decisions_index: str | None = None
    decisions_bodies: str | None = None
    eval_questions: str | None = None
