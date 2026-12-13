"""Session notes on Postgres. A note that has expired is never returned; it is deleted by `purge`."""

from __future__ import annotations

from collections.abc import Sequence

from memory_engine.adapters.postgres.db import Database, Row
from memory_engine.domain.models import Checkout, Note

_LIVE = "(n.pinned OR n.expires > now())"
_COLUMNS = """n.id, n.text, n.task, n.branch, n.commit, n.files, n.pinned,
              extract(epoch FROM n.created_at)::float8 AS created_at,
              extract(epoch FROM n.expires)::float8 AS expires"""


def _note(r: Row) -> Note:
    return Note(r["id"], r["text"], r["task"] or "", r["branch"] or "", r["commit"] or "", tuple(r["files"]),
                r["pinned"], r["created_at"], r["expires"])  # fmt: skip


class PostgresNoteStore:
    # The share of the question's words a note holds, in the configuration the documents use. A path is
    # searched by its parts as well.
    _MATCH = f"""
    WITH lex AS (
        SELECT quote_literal(l)::tsquery AS tq
        FROM unnest(tsvector_to_array(to_tsvector('russian', %(q)s))) AS l
    ),
    live AS (
        SELECT n.id, to_tsvector('russian', n.text || ' ' || coalesce(n.task, '') || ' '
                                 || array_to_string(n.files, ' ') || ' '
                                 || translate(array_to_string(n.files, ' '), '/._-', '    ')) AS tsv
        FROM memory_notes n WHERE n.project_id = %(project)s AND {_LIVE}
    ),
    m AS (
        SELECT live.id, count(*)::float8 / (SELECT count(*) FROM lex) AS match
        FROM live JOIN lex ON live.tsv @@ lex.tq GROUP BY live.id
    )
    SELECT {_COLUMNS} FROM m JOIN memory_notes n USING (id)
    WHERE m.match >= %(min_match)s
    ORDER BY m.match DESC, n.created_at DESC, n.id DESC
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def purge(self) -> int:
        return len(self.db.fetch("DELETE FROM memory_notes WHERE NOT pinned AND expires <= now() RETURNING id"))

    def add(self, checkout: Checkout, text: str, task: str, branch: str, commit: str,
            files: Sequence[str], days: float | None) -> Note:  # fmt: skip
        return _note(self.db.one(
            f"""
            INSERT INTO memory_notes AS n (project_id, text, task, branch, commit, files, pinned, expires)
            VALUES (%(project)s, %(text)s, %(task)s, %(branch)s, %(commit)s, %(files)s, %(days)s::float8 IS NULL,
                    now() + make_interval(secs => %(days)s::float8 * 86400))
            RETURNING {_COLUMNS}
            """,
            {"project": checkout.project_id, "text": text, "task": task or None, "branch": branch or None,
             "commit": commit or None, "files": list(files), "days": days},
        ))  # fmt: skip

    def match(self, checkout: Checkout, query: str, min_match: float) -> list[Note]:
        params = {"project": checkout.project_id, "q": query, "min_match": min_match}
        return [_note(r) for r in self.db.fetch(self._MATCH, params)]

    def listing(self, project: str) -> list[Note]:
        return [_note(r) for r in self.db.fetch(
            f"SELECT {_COLUMNS} FROM memory_notes n JOIN projects p ON p.id = n.project_id "
            f"WHERE p.name = %s AND {_LIVE} ORDER BY n.created_at DESC, n.id DESC",
            (project,),
        )]  # fmt: skip

    def delete(self, note_id: int, project: str) -> bool | None:
        """True: deleted; False: the note belongs to another project and stays; None: no such note."""
        gone = self.db.fetch(
            "DELETE FROM memory_notes n USING projects p WHERE n.id = %s AND p.id = n.project_id AND p.name = %s "
            "RETURNING n.id",
            (note_id, project),
        )
        if gone:
            return True
        return False if self.db.fetch("SELECT 1 FROM memory_notes WHERE id = %s", (note_id,)) else None
