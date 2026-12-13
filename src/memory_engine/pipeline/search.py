"""One question: run the enabled legs, fuse, build the answer."""

from __future__ import annotations

import time
from collections.abc import Mapping

from memory_engine.domain.config import GRAPH_LEG, SHORT, WORD_LEGS, QueryConfig
from memory_engine.domain.models import (
    MEANING,
    NO_SYMBOL,
    NOTHING,
    SURE,
    WEAK,
    Answer,
    FusedHit,
    Hit,
    Scope,
    SyncReport,
    commits_differ,
)
from memory_engine.errors import LegUnavailable
from memory_engine.pipeline import calls, context
from memory_engine.pipeline import notes as session_notes
from memory_engine.pipeline.fusion import merge, rrf
from memory_engine.pipeline.tokens import cut_to_tokens
from memory_engine.ports import Annotator, CodeReader, NoteStore, Repository, Reranker, Retriever, SectionReader


def match_state(words_low: bool, rerank_best: float | None, rerank_min: float) -> str:
    """One of `MATCH_STATES`, from the two signals the answer already has: the words rule and the reranker.

    A reranker that did not run decides nothing: the words rule alone says `weak` or `sure`.
    """
    if rerank_best is None:
        return WEAK if words_low else SURE
    if rerank_best < rerank_min:
        return NOTHING if words_low else WEAK
    return MEANING if words_low else SURE


def search(
    query: str,
    scope: Scope,
    config: QueryConfig,
    retrievers: Mapping[str, Retriever],
    unavailable: Mapping[str, str],
    report: SyncReport,
    partial: Mapping[str, str] | None = None,
    annotator: Annotator | None = None,
    reranker: Reranker | None = None,
    note_store: NoteStore | None = None,
    repository: Repository | None = None,
    code: CodeReader | None = None,
    sections: SectionReader | None = None,
) -> Answer:
    """`partial` names legs that run on an incomplete index; the answer says so."""
    started = time.perf_counter()
    results: dict[str, list[Hit]] = {}
    leg_ms: dict[str, float] = {}
    missing: dict[str, str] = {}
    leg_notes: dict[str, list[str]] = {}
    for name in config.enabled():
        retriever = retrievers.get(name)
        if retriever is None:
            # Never a silently partial answer: a leg that was asked for and did not run is named.
            missing[name] = unavailable.get(name, "not available")
            continue
        t0 = time.perf_counter()
        try:
            results[name] = retriever.search(query, scope, config.legs[name].k)
        except LegUnavailable as exc:
            missing[name] = str(exc)
            continue
        leg_ms[name] = (time.perf_counter() - t0) * 1000
        said = list(getattr(results[name], "notes", ()))
        if said:
            leg_notes[name] = said
        if partial and name in partial:
            missing[name] = partial[name]
    # A word leg whose best hit covers too little of the question has no signal: its order is noise and
    # must not outvote a leg that has one. If nothing else found anything, its hits are still the answer.
    left_out = {
        name: f"its best hit covers {max(h.match for h in hits):.0%} of the question's key words"
        for name, hits in results.items()
        if name in WORD_LEGS and hits and max(h.match for h in hits) < config.min_match
    }
    voting = {name: hits for name, hits in results.items() if name not in left_out}
    if not any(voting.values()):
        voting, left_out = results, {}
    # The graph leg starts from symbols the question names; without one it has no hit and no vote.
    graph = voting.pop(GRAPH_LEG, None)
    if graph is not None and not graph:
        left_out[GRAPH_LEG] = getattr(graph, "nothing", "") or NO_SYMBOL
    weights = {n: leg.weight for n, leg in config.legs.items()}
    fused = rrf(voting, weights, config.rrf_k)
    # Only the named symbol competes with the documents. What it is linked to answers another question
    # ("what calls it"), so it is listed after the fragments instead of taking places among them.
    named = [h for h in graph or () if not h.related]
    related = [h for h in graph or () if h.related]
    calls_ms = 0.0
    if code is not None and any(h.call for h in related):
        t0 = time.perf_counter()
        related = calls.locate(related, scope.checkout.root, code)
        calls_ms = (time.perf_counter() - t0) * 1000
    if named:
        fused = merge(fused, named, GRAPH_LEG, weights.get(GRAPH_LEG, 1.0), config.rrf_k)
    reranked, rerank_ms, rerank_best = 0, 0.0, None
    if config.rerank and reranker is None:
        missing["rerank"] = unavailable.get("rerank", "not available")
    elif config.rerank and reranker is not None and fused:
        head = fused[: config.rerank_top]
        t0 = time.perf_counter()
        try:
            texts = [cut_to_tokens(f"{f.hit.heading_trail}\n{f.hit.text}", config.rerank_tokens) for f in head]
            scores = reranker.score(query, texts)
        except LegUnavailable as exc:
            # The order of the legs stays, and the answer says the reranker did not run.
            missing["rerank"] = str(exc)
        else:
            order = sorted(range(len(head)), key=lambda i: -scores[i])
            fused = [FusedHit(head[i].hit, scores[i], head[i].legs) for i in order] + fused[len(head) :]
            reranked, rerank_ms, rerank_best = len(head), (time.perf_counter() - t0) * 1000, max(scores)
    shown = [f.hit.chunk_id for f in fused[: config.max_fragments]]
    notes = annotator.notes(scope, shown) if annotator is not None else {}
    best = max((h.match for hits in results.values() for h in hits), default=0.0)
    state = match_state(best < config.min_match, rerank_best, config.rerank_min)
    answer = Answer(
        project=scope.checkout.project,
        checkout=scope.checkout.root,
        head=scope.checkout.head,
        query=query,
        preset=config.preset,
        files_reindexed=report.files_reindexed,
        files_seen=report.files_seen,
        index_ms=report.ms,
        leg_ms=leg_ms,
        missing=missing,
        left_out=left_out,
        leg_notes=leg_notes,
        weak=state in (NOTHING, WEAK),
        match=state,
        graph=report.graph,
        graph_commit=report.graph_commit if report.graph else "",
        graph_stale=commits_differ(report.graph_commit, scope.checkout.head) if report.graph else None,
        reranker=reranker.id if reranker is not None and reranked else "",
        reranked=reranked,
        rerank_ms=rerank_ms,
        rerank_best=rerank_best,
        calls_ms=calls_ms,
    )
    if note_store is not None and repository is not None:
        # Beside the answer, like `related`: a note is no hit and has no say in `weak` above.
        t0 = time.perf_counter()
        answer.notes, answer.notes_found = session_notes.recall(note_store, repository, query, scope.checkout, config)
        answer.notes_ms = (time.perf_counter() - t0) * 1000
    around: tuple[Hit | None, Hit | None] = (None, None)
    # A code location (negative id) is no section and has no neighbours in the index.
    if sections is not None and config.detail == SHORT and not answer.weak and fused and fused[0].hit.chunk_id > 0:
        around = sections.around(scope, fused[0].hit.path, fused[0].hit.chunk_id)
    context.build(answer, fused, config, notes, related, around)
    answer.total_ms = report.ms + (time.perf_counter() - started) * 1000
    return answer
