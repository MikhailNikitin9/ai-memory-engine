"""Read-only facts about the index, and the query log."""

from __future__ import annotations

import time
from typing import Any

from psycopg.types.json import Jsonb

from memory_engine.adapters.postgres.db import Database
from memory_engine.domain.models import Answer, Checkout


def ping(db: Database) -> bool:
    return bool(db.one("SELECT 1 AS ok")["ok"])


def overview(db: Database, root: str | None = None, provider_id: str = "") -> dict[str, Any]:
    extensions = {
        r["extname"]: r["extversion"]
        for r in db.fetch("SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pg_trgm')")
    }
    projects = db.fetch(
        """
        SELECT p.name,
               (SELECT count(*) FROM checkouts c WHERE c.project_id = p.id) AS checkouts,
               (SELECT count(*) FROM files f WHERE f.project_id = p.id) AS files,
               (SELECT count(*) FROM files f WHERE f.project_id = p.id AND f.status = 'history') AS history_files,
               (SELECT count(*) FROM chunks c WHERE c.project_id = p.id) AS chunks,
               (SELECT count(*) FROM identifiers i WHERE i.project_id = p.id) AS identifiers
        FROM projects p ORDER BY p.name
        """
    )
    out: dict[str, Any] = {
        "extensions": extensions,
        "database_bytes": db.one("SELECT pg_database_size(current_database()) AS n")["n"],
        "projects": projects,
        "vectors": db.one("SELECT count(*) AS n FROM embeddings WHERE provider_id = %s", (provider_id,))["n"],
        "checkout": None,
    }
    if root:
        rows = db.fetch(
            """
            SELECT p.name AS project, c.root, c.head, c.seen_at::text AS seen_at,
                   (SELECT count(*) FROM checkout_files cf WHERE cf.checkout_id = c.id) AS files,
                   (SELECT count(DISTINCT ch.text_hash) FROM checkout_files cf
                    JOIN chunks ch ON ch.project_id = cf.project_id AND ch.file_hash = cf.hash
                    WHERE cf.checkout_id = c.id) AS sections,
                   (SELECT count(DISTINCT ch.text_hash) FROM checkout_files cf
                    JOIN chunks ch ON ch.project_id = cf.project_id AND ch.file_hash = cf.hash
                    WHERE cf.checkout_id = c.id AND NOT EXISTS
                        (SELECT 1 FROM embeddings e
                         WHERE e.chunk_text_hash = ch.text_hash AND e.provider_id = %s)) AS sections_without_vector,
                   (SELECT count(*) FROM decisions d
                    WHERE d.project_id = c.project_id AND d.source_hash = c.decisions_hash) AS decisions,
                   (SELECT count(*) FROM decisions d
                    WHERE d.project_id = c.project_id AND d.source_hash = c.decisions_hash
                      AND d.chunk_id IS NOT NULL) AS decisions_with_section,
                   (SELECT count(*) FROM memory_notes n
                    WHERE n.project_id = c.project_id AND (n.pinned OR n.expires > now())) AS notes,
                   c.graph_build_id, extract(epoch FROM c.graph_built_at)::float8 AS graph_built_at
            FROM checkouts c JOIN projects p ON p.id = c.project_id WHERE c.root = %s
            """,
            (provider_id, root),
        )
        out["checkout"] = rows[0] if rows else {"root": root, "registered": False}
        build = rows[0].pop("graph_build_id") if rows else None
        built_at = rows[0].pop("graph_built_at") if rows else None
        if rows:
            rows[0]["graph"] = None
        if build is not None:
            rows[0]["graph"] = db.one(
                """
                SELECT b.built_at_commit, b.imported_at::text AS imported_at,
                       (SELECT count(*) FROM graph_nodes n WHERE n.build_id = b.id) AS nodes,
                       (SELECT count(*) FROM graph_edges e WHERE e.build_id = b.id) AS edges,
                       (SELECT count(*) FROM graph_edges e
                        WHERE e.build_id = b.id AND e.confidence = 'EXTRACTED') AS extracted_edges,
                       (SELECT count(*) FROM symbols s WHERE s.build_id = b.id) AS symbols
                FROM graph_builds b WHERE b.id = %s
                """,
                (build,),
            )
            # The same local time the answer header shows.
            rows[0]["graph"]["built_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(built_at or 0.0))
    return out


def log_query(db: Database, checkout: Checkout, config: dict[str, Any], answer: Answer,
              session: str | None = None, client: str | None = None) -> None:  # fmt: skip
    db.execute(
        "INSERT INTO query_log (project_id, checkout_id, config, leg_ms, hits, out_tokens, match, total_ms, "
        "rerank_ms, session, client) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (checkout.project_id, checkout.id, Jsonb(config),
         Jsonb({k: round(v, 1) for k, v in answer.leg_ms.items()}), len(answer.fragments), answer.tokens,
         answer.match, answer.total_ms, answer.rerank_ms if answer.reranked else None, session, client),
    )  # fmt: skip
