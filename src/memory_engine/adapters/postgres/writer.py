"""IndexWriter on Postgres: owns every write to the index."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from memory_engine.adapters.postgres.db import Connection, Database
from memory_engine.domain.config import ProjectConfig
from memory_engine.domain.models import Checkout, DecisionLog, Graph, IndexedFile, SourceFile

# Heading words weigh more than body words (label A against the default D).
_TSV = "setweight(to_tsvector('russian', %(trail)s), 'A') || to_tsvector('russian', %(text)s)"


def _clean(text: str) -> str:
    return text.replace("\x00", "")


def vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


class PostgresIndexWriter:
    def __init__(self, db: Database) -> None:
        self.db = db

    def register(self, root: str, head: str, config: ProjectConfig) -> Checkout:
        with self.db.pool.connection() as conn:
            project = conn.execute(
                "INSERT INTO projects (name) VALUES (%s) "
                "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id",
                (config.name,),
            ).fetchone()
            assert project is not None
            # A root that now belongs to another project starts from an empty listing.
            conn.execute(
                "DELETE FROM checkouts WHERE root = %s AND project_id <> %s", (root, project["id"])
            )
            checkout = conn.execute(
                "INSERT INTO checkouts (project_id, root, head) VALUES (%s, %s, %s) "
                "ON CONFLICT (root) DO UPDATE SET head = EXCLUDED.head, seen_at = now() RETURNING id",
                (project["id"], root, head),
            ).fetchone()
            assert checkout is not None
        return Checkout(checkout["id"], project["id"], config.name, root, head)

    def unknown(self, checkout: Checkout, files: Sequence[SourceFile], indexer: int) -> list[SourceFile]:
        hashes = list({f.hash for f in files})
        known = {
            r["hash"]
            for r in self.db.fetch(
                "SELECT hash FROM files WHERE project_id = %s AND hash = ANY(%s::text[]) AND indexer = %s",
                (checkout.project_id, hashes, indexer),
            )
        }
        out: dict[str, SourceFile] = {}
        for f in files:
            if f.hash not in known:
                out.setdefault(f.hash, f)
        return list(out.values())

    def store(self, checkout: Checkout, files: Sequence[IndexedFile], indexer: int) -> None:
        pid = checkout.project_id
        with self.db.pool.connection() as conn, conn.cursor() as cur:
            for item in files:
                f = item.file
                cur.execute("DELETE FROM chunks WHERE project_id = %s AND file_hash = %s", (pid, f.hash))
                cur.execute(
                    "INSERT INTO files (project_id, hash, kind, status, indexer) VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (project_id, hash) DO UPDATE SET kind = EXCLUDED.kind, "
                    "status = EXCLUDED.status, indexer = EXCLUDED.indexer, indexed_at = now()",
                    (pid, f.hash, f.kind, f.status, indexer),
                )
                if not item.chunks:
                    continue
                cur.executemany(
                    "INSERT INTO chunks (project_id, file_hash, ord, line_start, line_end, heading_trail, "
                    f"text, text_hash, tsv) VALUES (%(pid)s, %(hash)s, %(ord)s, %(ls)s, %(le)s, %(trail)s, "
                    f"%(text)s, %(th)s, {_TSV})",
                    [
                        {"pid": pid, "hash": f.hash, "ord": c.ord, "ls": c.line_start, "le": c.line_end,
                         "trail": c.heading_trail, "text": c.text, "th": c.text_hash}
                        for c in item.chunks
                    ],
                )  # fmt: skip
                cur.execute(
                    "SELECT id, ord FROM chunks WHERE project_id = %s AND file_hash = %s", (pid, f.hash)
                )
                ids = {r["ord"]: r["id"] for r in cur.fetchall()}
                rows = [(pid, token, ids[c.ord], n) for c in item.chunks for token, n in c.identifiers]
                if rows:
                    cur.executemany(
                        "INSERT INTO identifiers (project_id, token, chunk_id, n) VALUES (%s, %s, %s, %s)",
                        rows,
                    )

    def set_listing(self, checkout: Checkout, files: Sequence[SourceFile]) -> int:
        pid, cid = checkout.project_id, checkout.id
        paths = [f.path for f in files]
        hashes = [f.hash for f in files]
        statuses = [f.status for f in files]
        with self.db.pool.connection() as conn:
            removed = conn.execute(
                "DELETE FROM checkout_files WHERE checkout_id = %s AND NOT (path = ANY(%s::text[]))", (cid, paths)
            ).rowcount
            conn.execute(
                "INSERT INTO checkout_files (project_id, checkout_id, path, hash) "
                "SELECT %s, %s, v.path, v.hash FROM unnest(%s::text[], %s::text[]) AS v(path, hash) "
                "ON CONFLICT (checkout_id, path) DO UPDATE SET hash = EXCLUDED.hash "
                "WHERE checkout_files.hash <> EXCLUDED.hash",
                (pid, cid, paths, hashes),
            )
            conn.execute(
                "UPDATE files f SET status = v.status "
                "FROM (SELECT DISTINCT ON (hash) hash, status FROM unnest(%s::text[], %s::text[]) "
                "      AS u(hash, status) ORDER BY hash, status) v "
                "WHERE f.project_id = %s AND f.hash = v.hash AND f.status <> v.status",
                (hashes, statuses, pid),
            )
            # Content no checkout holds any more goes away with its chunks and identifiers.
            conn.execute(
                "DELETE FROM files f WHERE f.project_id = %s AND NOT EXISTS "
                "(SELECT 1 FROM checkout_files cf WHERE cf.project_id = f.project_id AND cf.hash = f.hash)",
                (pid,),
            )
        return removed

    _WITHOUT_VECTOR = """
        FROM checkout_files cf
        JOIN chunks c ON c.project_id = cf.project_id AND c.file_hash = cf.hash
        WHERE cf.checkout_id = %(checkout)s
          AND NOT EXISTS (SELECT 1 FROM embeddings e
                          WHERE e.chunk_text_hash = c.text_hash AND e.provider_id = %(provider)s)
    """

    def vectors_missing(self, checkout: Checkout, provider_id: str) -> tuple[int, int]:
        row = self.db.one(
            f"SELECT count(DISTINCT c.text_hash) AS chunks, count(DISTINCT cf.path) AS files {self._WITHOUT_VECTOR}",
            {"checkout": checkout.id, "provider": provider_id},
        )
        return int(row["chunks"]), int(row["files"])

    def texts_without_vectors(self, checkout: Checkout, provider_id: str, limit: int) -> list[tuple[str, str]]:
        rows = self.db.fetch(
            f"SELECT DISTINCT ON (c.text_hash) c.text_hash, c.text {self._WITHOUT_VECTOR} "
            "ORDER BY c.text_hash LIMIT %(limit)s",
            {"checkout": checkout.id, "provider": provider_id, "limit": limit},
        )
        return [(r["text_hash"], r["text"]) for r in rows]

    def store_vectors(self, provider_id: str, vectors: Sequence[tuple[str, Sequence[float]]]) -> None:
        if not vectors:
            return
        with self.db.pool.connection() as conn, conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO embeddings (chunk_text_hash, provider_id, vec) VALUES (%s, %s, %s::vector) "
                "ON CONFLICT DO NOTHING",
                [(text_hash, provider_id, vector_literal(vec)) for text_hash, vec in vectors],
            )

    def use_graph(self, checkout: Checkout, source_hash: str | None, built_at: float | None = None) -> bool:
        built = datetime.fromtimestamp(built_at, UTC) if built_at is not None else None
        with self.db.pool.connection() as conn:
            build = conn.execute(
                "SELECT id FROM graph_builds WHERE project_id = %s AND source_hash = %s",
                (checkout.project_id, source_hash),
            ).fetchone()
            seen = (build and build["id"], built if build else None)
            conn.execute(
                "UPDATE checkouts SET graph_build_id = %s, graph_built_at = %s WHERE id = %s "
                "AND (graph_build_id, graph_built_at) IS DISTINCT FROM (%s::int, %s::timestamptz)",
                (*seen, checkout.id, *seen),
            )
            if build is None:
                self._drop_unused_graphs(conn, checkout.project_id)
        return build is not None

    def graph_commit(self, checkout: Checkout) -> str | None:
        rows = self.db.fetch(
            "SELECT b.built_at_commit FROM checkouts c JOIN graph_builds b ON b.id = c.graph_build_id "
            "WHERE c.id = %s",
            (checkout.id,),
        )
        return rows[0]["built_at_commit"] if rows else None

    @staticmethod
    def _drop_unused_graphs(conn: Connection, project_id: int) -> None:
        # A build no checkout sees any more goes away with its nodes, edges and symbols.
        conn.execute(
            "DELETE FROM graph_builds b WHERE b.project_id = %s AND NOT EXISTS "
            "(SELECT 1 FROM checkouts c WHERE c.graph_build_id = b.id)",
            (project_id,),
        )

    def store_graph(self, checkout: Checkout, graph: Graph) -> None:
        pid = checkout.project_id
        with self.db.pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO graph_builds (project_id, source_hash, built_at_commit) VALUES (%s, %s, %s) "
                "RETURNING id",
                (pid, graph.source_hash, graph.built_at_commit),
            )
            row = cur.fetchone()
            assert row is not None
            build = row["id"]
            with cur.copy(
                "COPY graph_nodes (project_id, build_id, key, label, kind, path, line) FROM STDIN"
            ) as copy:
                for n in graph.nodes:
                    copy.write_row((pid, build, _clean(n.key), _clean(n.label), n.kind, n.path, n.line))
            cur.execute("SELECT id, key FROM graph_nodes WHERE build_id = %s", (build,))
            ids = {r["key"]: r["id"] for r in cur.fetchall()}
            with cur.copy(
                "COPY graph_edges (project_id, build_id, src, dst, relation, confidence) FROM STDIN"
            ) as copy:
                for e in graph.edges:
                    copy.write_row((pid, build, ids[_clean(e.src)], ids[_clean(e.dst)], e.relation, e.confidence))
            with cur.copy(
                "COPY symbols (project_id, build_id, node_id, name, kind, path, line) FROM STDIN"
            ) as copy:
                for s in graph.symbols:
                    copy.write_row((pid, build, ids[_clean(s.node)], _clean(s.name), s.kind, s.path, s.line))
            cur.execute(
                "UPDATE checkouts SET graph_build_id = %s, graph_built_at = %s WHERE id = %s",
                (build, datetime.fromtimestamp(graph.built_at, UTC), checkout.id),
            )
            self._drop_unused_graphs(conn, pid)

    def use_decisions(self, checkout: Checkout, source_hash: str | None) -> bool:
        with self.db.pool.connection() as conn:
            known = source_hash is not None and conn.execute(
                "SELECT 1 FROM checkouts WHERE project_id = %s AND decisions_hash = %s LIMIT 1",
                (checkout.project_id, source_hash),
            ).fetchone() is not None
            if known or source_hash is None:
                conn.execute(
                    "UPDATE checkouts SET decisions_hash = %s WHERE id = %s AND decisions_hash IS DISTINCT FROM %s",
                    (source_hash, checkout.id, source_hash),
                )
                self._drop_unused_decisions(conn, checkout.project_id)
        return known

    @staticmethod
    def _drop_unused_decisions(conn: Connection, project_id: int) -> None:
        conn.execute(
            "DELETE FROM decisions d WHERE d.project_id = %s AND NOT EXISTS "
            "(SELECT 1 FROM checkouts c WHERE c.project_id = d.project_id AND c.decisions_hash = d.source_hash)",
            (project_id,),
        )

    def store_decisions(self, checkout: Checkout, log: DecisionLog) -> None:
        pid = checkout.project_id
        with self.db.pool.connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM decisions WHERE project_id = %s AND source_hash = %s", (pid, log.source_hash))
            if log.decisions:
                cur.executemany(
                    "INSERT INTO decisions (project_id, source_hash, date, status, title, refs, chunk_id) "
                    "VALUES (%(pid)s, %(hash)s, %(date)s::date, %(status)s, %(title)s, %(refs)s::text[], "
                    "(SELECT c.id FROM chunks c WHERE c.project_id = %(pid)s AND c.file_hash = %(file)s "
                    "  AND %(line)s::int BETWEEN c.line_start AND c.line_end ORDER BY c.line_start LIMIT 1))",
                    [
                        {"pid": pid, "hash": log.source_hash, "date": d.date, "status": d.status,
                         "title": _clean(d.title), "refs": list(d.refs), "file": d.file_hash, "line": d.line}
                        for d in log.decisions
                    ],
                )  # fmt: skip
            cur.execute("UPDATE checkouts SET decisions_hash = %s WHERE id = %s", (log.source_hash, checkout.id))
            self._drop_unused_decisions(conn, pid)
