"""Source `graphify`: the code graph of a checkout, read from the export `[graph] path` names.

The format is a node-link JSON object:

- `nodes`: objects with `id`, `label`, `file_type` (`code`, `document`, ...), `source_file` (relative to the
  checkout, or absolute inside it) and `source_location` (`L<line>`);
- `links` (or `edges`): objects with `source`, `target`, `relation` and `confidence` (`EXTRACTED` for an edge
  read from the files, anything else for a guess);
- `built_at_commit` (optional): the commit of the checkout the graph was built from. The export carries no
  hash per file, so this commit is the only thing a file can be compared with.

Every `code` node with a file is a symbol. Its name is the label without the decoration the export adds to
callables (a leading `.` on methods, a trailing `()`).

The export makes a node for a name wherever a file names it, defined there or not (a class imported from a
library gets one node per file that uses it). What tells the two apart is the structure: a definition is held
by its file or its class (an edge `contains`, `defines` or `method` points at it), or holds something itself;
a node nothing holds is a mention of a name, and is imported as a symbol of kind `mention`.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from memory_engine.adapters.sources.markdown import _git
from memory_engine.domain.config import ProjectConfig
from memory_engine.domain.models import (
    FILE_CHANGED,
    FILE_GONE,
    FILE_UNVERIFIED,
    MENTION,
    Graph,
    GraphEdge,
    GraphNode,
    Symbol,
)
from memory_engine.errors import SourceError
from memory_engine.pipeline.hashing import content_hash

# Bump when the import rules change: known exports are then imported again.
IMPORT_VERSION = 3
CODE = "code"
# The relations by which the export places one node inside another.
_HOLDS = frozenset({"contains", "defines", "method"})
_LINE = re.compile(r"L(\d+)")
_COMMIT = re.compile(r"[0-9a-f]{7,64}")


def _text(value: Any) -> str:
    return str(value if value is not None else "").replace("\x00", "")


def _relative(source_file: Any, root: Path) -> str | None:
    if not isinstance(source_file, str) or not source_file.strip():
        return None
    path = Path(_text(source_file).strip())
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError:
            return path.as_posix()  # outside this checkout: kept as it is, reported as not in the checkout
    return PurePosixPath(path.as_posix()).as_posix()


def _line(location: Any) -> int | None:
    m = _LINE.match(location) if isinstance(location, str) else None
    return int(m.group(1)) if m else None


def _symbol(node: GraphNode, placed: bool = True) -> Symbol | None:
    if node.kind != CODE or not node.path:
        return None
    label = node.label.strip()
    name = label.removesuffix("()").lstrip(".")
    if not name:
        return None
    if label == PurePosixPath(node.path).name:
        kind = "file"
    elif label.endswith("()"):
        kind = "method" if label.startswith(".") else "function"
    else:
        kind = "symbol"
    if kind != "file" and not placed:
        kind = MENTION
    return Symbol(node.key, name, kind, node.path, node.line)


def parse(data: bytes, root: str, built_at: float) -> Graph:
    try:
        export = json.loads(data)
    except ValueError as exc:
        raise SourceError(f"not valid JSON: {exc}") from exc
    nodes_in = export.get("nodes") if isinstance(export, dict) else None
    links = (export.get("links") or export.get("edges") or []) if isinstance(export, dict) else None
    if not isinstance(nodes_in, list) or not isinstance(links, list):
        raise SourceError("not a graph export: it needs a `nodes` list and a `links` list")
    base = Path(root)
    nodes: dict[str, GraphNode] = {}
    for item in nodes_in:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        key = _text(item["id"])
        nodes.setdefault(key, GraphNode(
            key=key,
            label=_text(item.get("label") or key),
            kind=_text(item.get("file_type")),
            path=_relative(item.get("source_file"), base),
            line=_line(item.get("source_location")),
        ))  # fmt: skip
    edges = tuple(
        GraphEdge(_text(e["source"]), _text(e["target"]), _text(e.get("relation")),
                  _text(e.get("confidence")).upper())
        for e in links
        if isinstance(e, dict) and _text(e.get("source")) in nodes and _text(e.get("target")) in nodes
    )  # fmt: skip
    placed = {key for e in edges if e.relation in _HOLDS for key in (e.src, e.dst)}
    symbols = tuple(s for s in (_symbol(n, n.key in placed) for n in nodes.values()) if s is not None)
    commit = export.get("built_at_commit")
    commit = commit.strip().lower() if isinstance(commit, str) else ""
    return Graph(f"{IMPORT_VERSION}:{content_hash(data)}", built_at, tuple(nodes.values()), edges, symbols,
                 commit if _COMMIT.fullmatch(commit) else None)  # fmt: skip


def _blobs(done: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in done.stdout.decode("utf-8", "surrogateescape").split("\0"):
        meta, _, path = entry.partition("\t")
        if path:
            out[path] = meta.split()[-1]
    return out


def file_notes(root: str, paths: Sequence[str], commit: str | None) -> tuple[dict[str, str], str]:
    """What a graph hit must say about its file in this checkout, and what the answer must say about them all.

    A file is as the graph saw it when its content in the working tree is the content it has in the commit
    the graph was built at — a modification time cannot tell (a pull or a checkout sets it anew). Without
    that commit nothing can be compared, and the second value says so; it is empty otherwise.
    """
    notes: dict[str, str] = {}
    present: list[str] = []
    for path in paths:
        relative = Path(path)
        inside = not relative.is_absolute() and ".." not in relative.parts
        if inside and (Path(root) / relative).is_file():
            present.append(path)
        else:
            notes[path] = FILE_GONE
    if not present:
        return notes, ""
    if not commit:
        why = "the graph export does not name the commit it was built at"
    else:
        then = _git(root, "ls-tree", "-z", commit, "--", *present)
        now = _git(root, "hash-object", "--", *present)
        hashes = now.stdout.decode().split()
        if then.returncode != 0:
            why = f"commit {commit[:12]} the graph was built at is not in this repository"
        elif now.returncode != 0 or len(hashes) != len(present):
            why = "git could not read the files of this checkout"
        else:
            built = _blobs(then)
            for path, blob in zip(present, hashes, strict=True):
                if path not in built:
                    notes[path] = f"{FILE_UNVERIFIED}: the file is not in commit {commit[:12]} the graph was built at"
                else:
                    notes[path] = "" if built[path] == blob else FILE_CHANGED
            return notes, ""
    notes.update(dict.fromkeys(present, FILE_UNVERIFIED))
    return notes, f"freshness of graph hits cannot be verified: {why}"


class GraphifySource:
    kind = "graphify"

    def __init__(self) -> None:
        # Hashing a large export on every question is wasted work: the hash is kept while the file's size and
        # modification time stay the same.
        self._seen: dict[str, tuple[tuple[int, int], str]] = {}
        self._broken: dict[str, tuple[tuple[int, int], str]] = {}

    def _file(self, root: str, config: ProjectConfig) -> Path:
        relative = Path(config.graph_path or "")
        if not config.graph_path or relative.is_absolute() or ".." in relative.parts:
            raise SourceError(f"[graph] path {config.graph_path!r} must stay inside the project")
        return Path(root) / relative

    def _read(self, root: str, config: ProjectConfig) -> tuple[bytes, os.stat_result]:
        path = self._file(root, config)
        try:
            return path.read_bytes(), path.stat()
        except OSError as exc:
            reason = "not found in this checkout" if isinstance(exc, FileNotFoundError) else exc.strerror
            raise SourceError(f"{config.graph_path}: {reason}") from exc

    def fingerprint(self, root: str, config: ProjectConfig) -> tuple[str, float]:
        path = self._file(root, config)
        try:
            stat = path.stat()
        except OSError as exc:
            reason = "not found in this checkout" if isinstance(exc, FileNotFoundError) else exc.strerror
            raise SourceError(f"{config.graph_path}: {reason}") from exc
        stamp = (stat.st_mtime_ns, stat.st_size)
        broken = self._broken.get(str(path))
        if broken is not None and broken[0] == stamp:
            raise SourceError(broken[1])  # the same unreadable export is not parsed again for every question
        seen = self._seen.get(str(path))
        if seen is None or seen[0] != stamp:
            data, stat = self._read(root, config)
            seen = ((stat.st_mtime_ns, stat.st_size), f"{IMPORT_VERSION}:{content_hash(data)}")
            self._seen[str(path)] = seen
        return seen[1], stat.st_mtime

    def load(self, root: str, config: ProjectConfig) -> Graph:
        data, stat = self._read(root, config)
        try:
            graph = parse(data, root, stat.st_mtime)
        except SourceError as exc:
            reason = f"{config.graph_path}: {exc}"
            self._broken[str(self._file(root, config))] = ((stat.st_mtime_ns, stat.st_size), reason)
            raise SourceError(reason) from exc
        self._seen[str(self._file(root, config))] = ((stat.st_mtime_ns, stat.st_size), graph.source_hash)
        return graph
