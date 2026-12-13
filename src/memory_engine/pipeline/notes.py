"""Session notes: short, agent-written, scanned for secrets, with an expiry."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import PurePosixPath

from memory_engine.domain.config import QueryConfig
from memory_engine.domain.models import Checkout, Note
from memory_engine.errors import NoteRefused
from memory_engine.pipeline import secrets
from memory_engine.ports import NoteStore, Repository

MAX_BYTES = 1024
MAX_TASK_BYTES = 200
MAX_FILES = 20
MAX_PATH_BYTES = 300


def _size(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def check(text: str, task: str, files: Sequence[str]) -> None:
    """Raises NoteRefused with the reason. The message never repeats what was given."""
    if not text.strip():
        raise NoteRefused("note refused: it is empty")
    try:
        (text + task + "".join(files)).encode("utf-8")
    except UnicodeEncodeError:
        raise NoteRefused("note refused: it holds a character that is not valid text; nothing was stored") from None
    size = _size(text)
    if size > MAX_BYTES:
        raise NoteRefused(
            f"note refused: {size} bytes, the limit is {MAX_BYTES}; nothing was stored — "
            "write a short summary (notes are not transcripts)"
        )
    if _size(task) > MAX_TASK_BYTES:
        raise NoteRefused(f"note refused: the task is over {MAX_TASK_BYTES} bytes; nothing was stored")
    if len(files) > MAX_FILES:
        raise NoteRefused(f"note refused: {len(files)} files, the limit is {MAX_FILES}; nothing was stored")
    for path in files:
        pure = PurePosixPath(path)
        if not path.strip() or _size(path) > MAX_PATH_BYTES or pure.is_absolute() or ".." in pure.parts:
            raise NoteRefused("note refused: files must be short paths relative to the checkout; nothing was stored")
    if "\x00" in text + task + "".join(files):
        raise NoteRefused("note refused: it holds a NUL character; nothing was stored")
    for part in (text, task, *files):
        kind = secrets.scan(part)
        if kind:
            raise NoteRefused(
                f"note refused: it seems to hold a secret ({kind}); nothing was stored — "
                "write the note without the value; if this is not a secret, rewrite the note without the "
                "unusual string"
            )


def remember(store: NoteStore, repository: Repository, checkout: Checkout, text: str, task: str = "",
             files: Sequence[str] = (), pin: bool = False, *, days: float) -> Note:  # fmt: skip
    """`days`: how long the note lives unless pinned."""
    text, task, files = text.strip(), task.strip(), [f.strip() for f in files if f.strip()]
    check(text, task, files)
    # Lazy expiry: every write clears what has expired.
    store.purge()
    return store.add(checkout, text, task, repository.branch(checkout.root), repository.commit(checkout.root),
                     files, None if pin else days)  # fmt: skip


def recall(store: NoteStore, repository: Repository, query: str, checkout: Checkout,
           config: QueryConfig) -> tuple[list[Note], int]:  # fmt: skip
    """The notes to show for a question (at most `max_notes`) and how many matched.

    Never a silently stale note: each is checked against the checkout as it is now."""
    found = store.match(checkout, query, config.min_match)
    if not found:
        return [], 0
    here = repository.branch(checkout.root)
    shown = [
        replace(note, outdated=repository.outdated(checkout.root, note.commit, note.files),
                other_branch=note.branch != here)  # fmt: skip
        for note in found[: config.max_notes]
    ]
    return shown, len(found)
