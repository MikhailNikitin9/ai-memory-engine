"""Correctness check: the installed model must reproduce the example of its model card."""

from __future__ import annotations

from memory_engine.adapters.llamacpp.embedding import LlamaEmbeddingProvider
from memory_engine.adapters.llamacpp.reranker import LlamaReranker

# The example of the Qwen3-Embedding-0.6B model card: two queries against two documents.
CARD_TASK = "Given a web search query, retrieve relevant passages that answer the query"
CARD_QUERIES = ("What is the capital of China?", "Explain gravity")
CARD_DOCUMENTS = (
    "The capital of China is Beijing.",
    "Gravity is a force that attracts two bodies towards each other. It gives weight to physical objects "
    "and is responsible for the movement of planets around the sun.",
)
CARD_SCORES = ((0.7645568251609802, 0.14142508804798126), (0.13549736142158508, 0.5999549627304077))
CARD_TOLERANCE = 0.02


def card_check(provider: LlamaEmbeddingProvider) -> list[tuple[str, float, float]]:
    """(label, measured, expected) for each query / document pair of the card."""
    queries = [provider.embed_task(CARD_TASK, q) for q in CARD_QUERIES]
    documents = provider.embed_documents(CARD_DOCUMENTS)
    rows = []
    for i, query in enumerate(queries):
        for j, document in enumerate(documents):
            got = sum(a * b for a, b in zip(query, document, strict=True))
            rows.append((f"query {i + 1} / document {j + 1}", got, CARD_SCORES[i][j]))
    return rows


# The reranker is checked on the same example: its card scores each query against its own document and
# shows both as relevant. Its numbers are for the unquantised model, so the check is the card's claim and
# its reverse — a query's own document is a clear "yes", the other query's document a clear "no".
RERANK_YES = 0.9
RERANK_NO = 0.1


def rerank_check(reranker: LlamaReranker) -> list[tuple[str, float, bool]]:
    """(label, probability of "yes", whether the pair is a query with its own document) for each pair."""
    rows = []
    for i, query in enumerate(CARD_QUERIES):
        for j, got in enumerate(reranker.score(query, CARD_DOCUMENTS)):
            rows.append((f"query {i + 1} / document {j + 1}", got, i == j))
    return rows


def rerank_right(score: float, relevant: bool) -> bool:
    return score >= RERANK_YES if relevant else score <= RERANK_NO
