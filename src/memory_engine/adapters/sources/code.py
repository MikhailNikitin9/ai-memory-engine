"""Source files of a checkout, read to look a line up: only what git lists, never a file kept from the index."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from memory_engine.adapters.sources.globs import matches
from memory_engine.adapters.sources.markdown import NEVER, _git

MAX_BYTES = 1_000_000


class CheckoutCode:
    def __init__(self, never: Sequence[str] = ()) -> None:
        self.never = tuple(never)

    def read(self, root: str, paths: Sequence[str]) -> Mapping[str, str | None]:
        allowed = [p for p in paths
                   if p and not PurePosixPath(p).is_absolute() and ".." not in PurePosixPath(p).parts
                   and not matches(p, NEVER) and not matches(p, self.never)]  # fmt: skip
        if not allowed:
            return {}
        # Literal: a path may hold characters git reads as a pattern.
        done = _git(root, "--literal-pathspecs", "ls-files", "-co", "--exclude-standard", "-z", "--", *allowed)
        if done.returncode != 0:
            return {}
        listed = set(done.stdout.decode("utf-8", "surrogateescape").split("\0"))
        out: dict[str, str | None] = {}
        for path in allowed:
            full = Path(root) / path
            if path not in listed or full.is_symlink() or not full.is_file():
                continue
            if full.stat().st_size > MAX_BYTES:
                out[path] = None
            else:
                out[path] = full.read_text("utf-8", "replace")
        return out
