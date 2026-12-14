"""Usage statistics: the one aggregate over the query log. Owns its SQL."""

from __future__ import annotations

from typing import Any

from memory_engine.adapters.postgres.db import Database
from memory_engine.domain.models import Usage
from memory_engine.pipeline.stats import EVAL_CLIENT, NOT_RECORDED

# Rows from before the match was logged carry no client either, so control runs among them cannot be told
# from real use: they are counted apart (`earlier`), never in the figures.
_SCOPE = """
    q.client IS DISTINCT FROM %(eval)s
    AND (%(project)s::int IS NULL OR q.project_id = %(project)s::int)
    AND (%(session)s::text IS NULL OR q.session = %(session)s::text)
    AND (%(since)s::float8 IS NULL OR q.at >= to_timestamp(%(since)s::float8))
"""
_WHERE = _SCOPE + " AND q.match IS NOT NULL"


def _filter(project_id: int | None, session: str | None, since: float | None) -> dict[str, Any]:
    return {"eval": EVAL_CLIENT, "project": project_id, "session": session, "since": since}


def _counts(db: Database, column: str, params: dict[str, Any]) -> dict[str, int]:
    rows = db.fetch(
        f"SELECT coalesce({column}, %(unknown)s) AS name, count(*) AS n FROM query_log q WHERE {_WHERE} "
        "GROUP BY 1 ORDER BY 2 DESC, 1",
        {**params, "unknown": NOT_RECORDED},
    )
    return {r["name"]: r["n"] for r in rows}


def project_id(db: Database, name: str) -> int | None:
    rows = db.fetch("SELECT id FROM projects WHERE name = %s", (name,))
    return rows[0]["id"] if rows else None


def usage(db: Database, project_id: int | None = None, session: str | None = None,
          since: float | None = None) -> Usage:  # fmt: skip
    """Every filter is optional: all projects, any session, all time. Queries of `mem eval` never count."""
    params = _filter(project_id, session, since)
    row = db.one(
        f"""
        SELECT count(*) AS queries,
               extract(epoch FROM min(q.at))::float8 AS first, extract(epoch FROM max(q.at))::float8 AS last,
               coalesce(sum(q.out_tokens), 0)::bigint AS tokens,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY q.out_tokens)::float8 AS tokens_median,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY q.total_ms)::float8 AS ms_median,
               count(q.rerank_ms) AS reranked,
               count(DISTINCT q.session) AS sessions
        FROM query_log q WHERE {_WHERE}
        """,
        params,
    )
    earlier = db.one(f"SELECT count(*) AS n FROM query_log q WHERE {_SCOPE} AND q.match IS NULL", params)["n"]
    presets = _counts(db, "q.config->>'preset'", params)
    return Usage(**row, earlier=earlier, match=_counts(db, "q.match", params), presets=presets,
                 clients=_counts(db, "q.client", params))  # fmt: skip


def by_project(db: Database, session: str | None = None, since: float | None = None) -> list[tuple[str, Usage]]:
    """(project name, its usage) for every project with a query under the filter, first used first."""
    rows = db.fetch(
        f"SELECT p.id, p.name FROM query_log q JOIN projects p ON p.id = q.project_id WHERE {_WHERE} "
        "GROUP BY p.id, p.name ORDER BY min(q.at), p.id",
        _filter(None, session, since),
    )
    return [(r["name"], usage(db, r["id"], session, since)) for r in rows]
