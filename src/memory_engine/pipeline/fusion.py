"""Reciprocal rank fusion of the search legs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from memory_engine.domain.models import FusedHit, Hit


def rrf(legs: Mapping[str, Sequence[Hit]], weights: Mapping[str, float], k: int = 60) -> list[FusedHit]:
    scores: dict[tuple[str, int], float] = {}
    first: dict[tuple[str, int], Hit] = {}
    seen_in: dict[tuple[str, int], list[str]] = {}
    for leg, hits in legs.items():
        for rank, hit in enumerate(hits, start=1):
            key = (hit.path, hit.chunk_id)
            scores[key] = scores.get(key, 0.0) + weights.get(leg, 1.0) / (k + rank)
            first.setdefault(key, hit)
            seen_in.setdefault(key, []).append(leg)
    fused = [FusedHit(first[key], score, tuple(seen_in[key])) for key, score in scores.items()]
    fused.sort(key=lambda f: (-f.score, f.hit.path, f.hit.line_start))
    return fused


def merge(fused: Sequence[FusedHit], hits: Sequence[Hit], leg: str, weight: float = 1.0, k: int = 60) -> list[FusedHit]:
    """Fuses an already fused ranking with the ranking of one more leg, as two rankings of equal standing.

    For a leg whose hits the other legs cannot find (code locations against document sections): inside one
    fusion such hits never have more than one vote and sink below every section two legs agree on.
    At equal score the fused ranking goes first.
    """
    entries: dict[tuple[str, int], tuple[Hit, float, tuple[str, ...], int]] = {}
    for rank, f in enumerate(fused, start=1):
        entries[(f.hit.path, f.hit.chunk_id)] = (f.hit, 1.0 / (k + rank), f.legs, len(entries))
    for rank, hit in enumerate(hits, start=1):
        key = (hit.path, hit.chunk_id)
        vote = weight / (k + rank)
        if key in entries:
            first, score, legs, order = entries[key]
            if leg not in legs:
                entries[key] = (first, score + vote, (*legs, leg), order)
        else:
            entries[key] = (hit, vote, (leg,), len(entries))
    ranked = sorted(entries.values(), key=lambda e: (-e[1], e[3]))
    return [FusedHit(hit, score, legs) for hit, score, legs, _ in ranked]
