"""Connection pool and schema migrations. The only package that imports the database driver."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

Row = dict[str, Any]
Connection = psycopg.Connection[Row]
_MIGRATION_LOCK = 846000001


class Database:
    def __init__(self, conninfo: str, *, max_size: int = 4, timeout: float = 15.0) -> None:
        self.pool: ConnectionPool[Connection] = ConnectionPool(
            conninfo,
            min_size=1,
            max_size=max_size,
            kwargs={"row_factory": dict_row},
            open=False,
        )
        self.pool.open(wait=True, timeout=timeout)

    def close(self) -> None:
        self.pool.close()

    def fetch(self, sql: str, params: Any = None) -> list[Row]:
        with self.pool.connection() as conn:
            return conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: Any = None) -> Row:
        rows = self.fetch(sql, params)
        if not rows:
            raise LookupError("query returned no row")
        return rows[0]

    def execute(self, sql: str, params: Any = None) -> None:
        with self.pool.connection() as conn:
            conn.execute(sql, params)

    def migrate(self, sql_dir: Path) -> list[str]:
        """Applies `NNN_*.sql` files not applied yet, in order; returns their names."""
        applied: list[str] = []
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK,))
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations").fetchall()}
            for path in sorted(sql_dir.glob("[0-9][0-9][0-9]_*.sql")):
                if path.name in done:
                    continue
                conn.execute(path.read_text(encoding="utf-8").encode())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                applied.append(path.name)
        return applied


def is_unavailable(exc: BaseException) -> bool:
    from psycopg_pool import PoolTimeout

    return isinstance(exc, psycopg.OperationalError | PoolTimeout)
