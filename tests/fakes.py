"""Stand-ins that need no model."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence

from memory_engine.errors import LegUnavailable

DIMENSION = 1024
# Words the fake treats as one meaning, so a question can match a section it shares no word with.
SYNONYMS = {"lend": "loan", "lending": "loan", "borrow": "loan", "borrowed": "loan", "duration": "period",
            "prolong": "renew", "prolonged": "renew", "extension": "renew", "renewed": "renew",
            "renewals": "renew", "renewal": "renew", "penalty": "fee", "overdue": "late"}  # fmt: skip


class FakeEmbedder:
    """Bag of words hashed into 1024 dimensions; `broken` makes it fail like a model that cannot start."""

    id = "fake-embedder:1024"

    def __init__(self) -> None:
        self.broken: str | None = None
        self.documents = 0
        self.queries: list[str] = []

    def _vector(self, text: str) -> list[float]:
        if self.broken:
            raise LegUnavailable(self.broken)
        vector = [0.0] * DIMENSION
        for word in re.findall(r"\w+", text.lower()):
            word = SYNONYMS.get(word, word)
            vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % DIMENSION] += 1.0
        norm = math.sqrt(sum(x * x for x in vector)) or 1.0
        return [x / norm for x in vector]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = [self._vector(t) for t in texts]
        self.documents += len(texts)
        return vectors

    def embed_query(self, query: str) -> list[float]:
        self.queries.append(query)
        return self._vector(query)
