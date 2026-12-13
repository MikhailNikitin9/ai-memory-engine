"""The search legs: full text, exact / fuzzy identifiers, meaning. Each retriever owns its SQL."""

from __future__ import annotations

from typing import Any

from memory_engine.adapters.postgres.db import Database, Row
from memory_engine.adapters.postgres.writer import vector_literal
from memory_engine.domain.models import Hit, Scope
from memory_engine.pipeline import identifiers
from memory_engine.ports import EmbeddingProvider

# The (path, chunk) pairs one checkout sees: its own text only, history hidden unless asked.
_SCOPE = """
    SELECT cf.path, f.status, c.id, c.line_start, c.line_end, c.heading_trail, c.text, c.tsv, c.text_hash
    FROM checkout_files cf
    JOIN files f ON f.project_id = cf.project_id AND f.hash = cf.hash
    JOIN chunks c ON c.project_id = f.project_id AND c.file_hash = f.hash
    WHERE cf.checkout_id = %(checkout)s
      AND (%(history)s OR f.status = 'current')
      AND (%(prefix)s::text IS NULL OR starts_with(cf.path, %(prefix)s::text))
"""


def _params(scope: Scope) -> dict[str, Any]:
    return {"checkout": scope.checkout.id, "history": scope.history, "prefix": scope.path_prefix or None}


def _hits(rows: list[Row], leg: str) -> list[Hit]:
    return [
        Hit(
            chunk_id=r["id"],
            path=r["path"],
            line_start=r["line_start"],
            line_end=r["line_end"],
            heading_trail=r["heading_trail"],
            text=r["text"],
            status=r["status"],
            leg=leg,
            score=float(r["score"]),
            match=float(r["match"]),
        )
        for r in rows
    ]


class FulltextRetriever:
    """Full text in the `russian` configuration (it stems English words too).

    Any word of the question may match; a word is worth more the rarer it is in this checkout, and more in
    a heading than in the body. `match` is the share of the question's weight a section covers.
    """

    name = "fulltext"
    weights = "{0.25, 0.4, 0.6, 1.0}"  # labels D (body), C, B, A (heading trail)

    _SQL = f"""
    WITH lex AS (
        SELECT l, quote_literal(l)::tsquery AS tq
        FROM unnest(tsvector_to_array(to_tsvector('russian', %(q)s))) AS l
    ),
    scope AS MATERIALIZED ({_SCOPE}),
    m AS (
        SELECT s.path, s.id, lex.l, ts_rank(%(weights)s::float4[], s.tsv, lex.tq, 1) AS r
        FROM scope s JOIN lex ON s.tsv @@ lex.tq
    ),
    df AS (SELECT lex.l, count(m.id)::float8 AS n FROM lex LEFT JOIN m ON m.l = lex.l GROUP BY lex.l),
    idf AS (
        SELECT df.l, ln(1 + (t.n - df.n + 0.5) / (df.n + 0.5)) AS w
        FROM df, (SELECT count(*)::float8 AS n FROM scope) t
    ),
    scored AS (
        SELECT m.path, m.id, sum(m.r * idf.w) AS score, sum(idf.w) / (SELECT sum(w) FROM idf) AS match
        FROM m JOIN idf USING (l)
        GROUP BY m.path, m.id
    )
    SELECT s.path, s.status, s.id, s.line_start, s.line_end, s.heading_trail, s.text, x.score, x.match
    FROM scored x JOIN scope s USING (path, id)
    ORDER BY x.score DESC, s.path, s.line_start
    LIMIT %(k)s
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        params = {**_params(scope), "q": query, "k": k, "weights": self.weights}
        return _hits(self.db.fetch(self._SQL, params), self.name)


class ExactRetriever:
    """Identifiers of the question against the identifier index: exact, partial, then trigram-similar."""

    name = "exact"
    min_similarity = 0.45
    min_partial = 4

    _SQL = f"""
    WITH qt AS (SELECT t FROM unnest(%(tokens)s::text[]) AS t),
    m AS (
        SELECT i.chunk_id, qt.t, i.n,
               CASE WHEN i.token = qt.t THEN 1.0
                    WHEN length(qt.t) >= %(min_partial)s AND strpos(i.token, qt.t) > 0
                        THEN 0.6 + 0.3 * length(qt.t)::float8 / length(i.token)
                    ELSE similarity(i.token, qt.t)::float8 END AS s
        FROM qt JOIN identifiers i
          ON i.project_id = %(project)s
         AND (i.token = qt.t
              OR (length(qt.t) >= %(min_partial)s AND i.token LIKE '%%' || qt.t || '%%')
              OR i.token %% qt.t)
    ),
    best AS (
        SELECT chunk_id, t, max(s) AS s, max(n) AS n FROM m WHERE s >= %(min_similarity)s GROUP BY 1, 2
    ),
    df AS (SELECT t, count(*) AS n FROM best GROUP BY t),
    scored AS (
        SELECT b.chunk_id, sum(b.s * b.s * (1 + 0.1 * ln(b.n)) / ln(2 + df.n)) AS score, max(b.s) AS match
        FROM best b JOIN df USING (t)
        GROUP BY b.chunk_id
    ),
    scope AS ({_SCOPE})
    SELECT s.path, s.status, s.id, s.line_start, s.line_end, s.heading_trail, s.text, x.match,
           x.score * CASE WHEN EXISTS (SELECT 1 FROM qt WHERE strpos(lower(s.heading_trail), qt.t) > 0)
                          THEN 1.5 ELSE 1.0 END AS score
    FROM scored x JOIN scope s ON s.id = x.chunk_id
    ORDER BY score DESC, s.path, s.line_start
    LIMIT %(k)s
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        tokens = identifiers.query_tokens(query)
        if not tokens:
            return []
        params = {
            **_params(scope),
            "project": scope.checkout.project_id,
            "tokens": tokens,
            "k": k,
            "min_partial": self.min_partial,
            "min_similarity": self.min_similarity,
        }
        return _hits(self.db.fetch(self._SQL, params), self.name)


class SemanticRetriever:
    """Meaning: cosine similarity between the question and each section this checkout sees.

    An exact scan: a checkout holds thousands of sections, not millions, and the scope filter comes first.
    `match` stays 0: similarity ranks sections well but does not tell an answer from no answer (the best
    hit of an unanswerable question scores like the best hit of an answerable one), so the weak-match
    notice keeps resting on the word legs.
    """

    name = "semantic"

    _SQL = f"""
    WITH scope AS MATERIALIZED ({_SCOPE})
    SELECT s.path, s.status, s.id, s.line_start, s.line_end, s.heading_trail, s.text,
           1 - (e.vec <=> %(q)s::vector) AS score, 0.0 AS match
    FROM scope s JOIN embeddings e ON e.chunk_text_hash = s.text_hash AND e.provider_id = %(provider)s
    ORDER BY e.vec <=> %(q)s::vector, s.path, s.line_start
    LIMIT %(k)s
    """

    def __init__(self, db: Database, provider: EmbeddingProvider) -> None:
        self.db = db
        self.provider = provider

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        vector = self.provider.embed_query(query)
        params = {**_params(scope), "q": vector_literal(vector), "provider": self.provider.id, "k": k}
        return _hits(self.db.fetch(self._SQL, params), self.name)


class SectionNeighbours:
    """The section before and the one after a section, in the file as this checkout sees it; no text."""

    _SQL = """
    SELECT cf.path, f.status, n.id, n.line_start, n.line_end, n.heading_trail, n.ord - c.ord AS side
    FROM chunks c
    JOIN chunks n ON n.project_id = c.project_id AND n.file_hash = c.file_hash AND n.ord IN (c.ord - 1, c.ord + 1)
    JOIN files f ON f.project_id = c.project_id AND f.hash = c.file_hash
    JOIN checkout_files cf ON cf.project_id = c.project_id AND cf.hash = c.file_hash
    WHERE c.id = %(chunk)s AND cf.checkout_id = %(checkout)s AND cf.path = %(path)s
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def around(self, scope: Scope, path: str, chunk_id: int) -> tuple[Hit | None, Hit | None]:
        rows = self.db.fetch(self._SQL, {"chunk": chunk_id, "checkout": scope.checkout.id, "path": path})
        sides = {
            r["side"]: Hit(r["id"], r["path"], r["line_start"], r["line_end"], r["heading_trail"], "", r["status"],
                           "", 0.0)
            for r in rows
        }  # fmt: skip
        return sides.get(-1), sides.get(1)
