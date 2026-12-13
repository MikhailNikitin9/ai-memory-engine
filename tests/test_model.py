"""Checks with the real models; skipped when `mem setup` has not installed them."""

from __future__ import annotations

import math
import os
import time

import pytest

from memory_engine.adapters.llamacpp.check import CARD_TOLERANCE, card_check, rerank_check, rerank_right
from memory_engine.adapters.llamacpp.embedding import LlamaEmbeddingProvider
from memory_engine.adapters.llamacpp.reranker import LlamaReranker
from memory_engine.settings import Settings


@pytest.fixture
def provider() -> object:
    made = LlamaEmbeddingProvider(Settings().config_dir, idle_seconds=2.0)
    if not made.installed():
        pytest.skip("no embedding model installed (mem setup)")
    yield made
    made.close()


def test_model_reproduces_its_card(provider: LlamaEmbeddingProvider) -> None:
    rows = card_check(provider)
    assert len(rows) == 4
    for label, got, want in rows:
        assert abs(got - want) <= CARD_TOLERANCE, (label, got, want)


def test_vectors_are_full_size_and_normalised(provider: LlamaEmbeddingProvider) -> None:
    vectors = provider.embed_documents(["A reader keeps a book for 21 days.", "Читатель держит книгу 21 день."])
    vectors.append(provider.embed_query("how long may a book be kept"))
    for vector in vectors:
        assert len(vector) == 1024 and math.sqrt(sum(x * x for x in vector)) == pytest.approx(1.0, abs=1e-4)
    same_meaning = sum(a * b for a, b in zip(vectors[0], vectors[1], strict=True))
    assert same_meaning > 0.6  # one sentence in two languages


def test_model_unloads_when_idle_and_loads_again(provider: LlamaEmbeddingProvider) -> None:
    server = provider.server
    provider.embed_documents(["first use loads the model"])
    pid = server.pid
    assert pid is not None and server.loads == 1 and server.rss() > 100 * 1024 * 1024
    deadline = time.monotonic() + 20
    while server.running and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not server.running and server.unloads == 1
    with pytest.raises(OSError):
        os.kill(pid, 0)  # the process is gone, and its memory with it
    provider.embed_documents(["the next use loads it again"])
    assert server.loads == 2 and server.running


def test_reranker_tells_the_card_pairs_apart() -> None:
    reranker = LlamaReranker(Settings().config_dir, idle_seconds=2.0)
    if not reranker.installed():
        pytest.skip("no reranker installed (mem setup)")
    try:
        rows = rerank_check(reranker)
    finally:
        reranker.close()
    assert len(rows) == 4
    for label, score, relevant in rows:
        assert rerank_right(score, relevant), (label, score)
