"""Source `decisions_md`: a decision log kept in markdown, as `[decisions]` names it.

- `bodies` (a glob): files in which every decision starts with a heading that begins with its ISO date,
  `## 2026-01-15 — Title`;
- `index` (one file, optional): one line per decision, `2026-01-15 · status · Title`, with `·` or `|` between
  the fields; the title may be a markdown link. The index is where a decision's status comes from.

A decision of the index and a body are the same decision when the date and the title are the same.
"""

from __future__ import annotations

import re
from datetime import date as iso_date
from pathlib import Path

from memory_engine.adapters.sources.globs import matches
from memory_engine.adapters.sources.markdown import MAX_BYTES, NEVER
from memory_engine.domain.config import ProjectConfig
from memory_engine.domain.models import Decision, DecisionLog
from memory_engine.errors import SourceError
from memory_engine.pipeline import identifiers
from memory_engine.pipeline.hashing import content_hash
from memory_engine.pipeline.indexing import INDEXER_VERSION

_DATE = r"(\d{4}-\d{2}-\d{2})"
_BODY = re.compile(rf"^#{{1,6}}[ \t]+{_DATE}\s*(?:[—–:-]\s*)?(.+?)[ \t]*#*[ \t]*$")
_INDEX = re.compile(rf"^\s*(?:[-*+]\s+)?{_DATE}\s*[·|]\s*([^·|]+?)\s*[·|]\s*(.+?)\s*$")
_LINK = re.compile(r"^\[(.+)\]\([^)]*\)$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")


def _key(date: str, title: str) -> tuple[str, str]:
    return date, " ".join(title.lower().split())


def _is_date(text: str) -> bool:
    try:
        iso_date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _refs(title: str) -> tuple[str, ...]:
    return tuple(token for token, _ in identifiers.extract(title))


def parse_index(text: str) -> dict[tuple[str, str], tuple[str, str, str]]:
    """(date, normalised title) -> (date, status, title), in the order of the file."""
    out: dict[tuple[str, str], tuple[str, str, str]] = {}
    for line in text.split("\n"):
        m = _INDEX.match(line)
        if not m or not _is_date(m.group(1)):
            continue
        link = _LINK.match(m.group(3))
        title = link.group(1) if link else m.group(3)
        out.setdefault(_key(m.group(1), title), (m.group(1), m.group(2).strip(), title))
    return out


def parse_bodies(text: str) -> list[tuple[str, str, int]]:
    """(date, title, 1-based line of the heading) of every decision in a body file."""
    out: list[tuple[str, str, int]] = []
    fence: str | None = None
    for n, line in enumerate(text.split("\n"), start=1):
        f = _FENCE.match(line)
        if fence is not None:
            if f and f.group(1) == fence:
                fence = None
            continue
        if f:
            fence = f.group(1)
            continue
        m = _BODY.match(line)
        if m and _is_date(m.group(1)):
            out.append((m.group(1), m.group(2).strip(), n))
    return out


class DecisionsMdSource:
    kind = "decisions_md"

    def _inside(self, root: str, relative: str, what: str) -> None:
        if Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise SourceError(f"[decisions] {what} {relative!r} must stay inside the project")

    def read(self, root: str, config: ProjectConfig) -> DecisionLog:
        base = Path(root)
        parts: list[bytes] = [str(INDEXER_VERSION).encode()]
        index: dict[tuple[str, str], tuple[str, str, str]] = {}
        if config.decisions_index:
            self._inside(root, config.decisions_index, "index")
            try:
                data = (base / config.decisions_index).read_bytes()
            except OSError:
                data = b""  # a log without its index still has its bodies; statuses are then unknown
            parts.append(data)
            index = parse_index(data.decode("utf-8", "replace"))
        decisions: list[Decision] = []
        seen: set[tuple[str, str]] = set()
        if config.decisions_bodies:
            self._inside(root, config.decisions_bodies, "bodies")
            for path in sorted(base.glob(config.decisions_bodies)):
                relative = path.relative_to(base).as_posix()
                if matches(relative, NEVER) or matches(relative, config.never):
                    continue
                if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
                    continue
                data = path.read_bytes()
                parts.append(relative.encode() + b"\0" + data)
                # The same bytes the markdown source hashes: the decision finds its section by this hash.
                file_hash = content_hash(data)
                for date, title, line in parse_bodies(data.decode("utf-8", "replace").replace("\x00", "")):
                    key = _key(date, title)
                    seen.add(key)
                    status = index[key][1] if key in index else ""
                    decisions.append(Decision(date, status, title, _refs(title), file_hash, line))
        for key, (date, status, title) in index.items():
            if key not in seen:
                decisions.append(Decision(date, status, title, _refs(title), None, None))
        return DecisionLog(content_hash(b"\0\0".join(parts)), tuple(decisions))
