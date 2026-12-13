"""Interfaces between the pipeline and the outside world."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from memory_engine.domain.config import ProjectConfig
from memory_engine.domain.models import Checkout, DecisionLog, Graph, Hit, IndexedFile, Note, Scope, SourceFile


class EmbeddingProvider(Protocol):
    @property
    def id(self) -> str:
        """Model + revision + quantisation + dimension."""
        ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]:
        """A model with a query instruction adds its own fixed one; nothing of the project goes in."""
        ...


class Reranker(Protocol):
    @property
    def id(self) -> str: ...

    def score(self, query: str, texts: Sequence[str]) -> list[float]: ...


class Retriever(Protocol):
    """One search leg. Each implementation owns its SQL."""

    name: str

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]: ...


class Source(Protocol):
    """Turns a checkout's files into indexable items, as `memory.toml` configures."""

    kind: str

    def list(self, root: str, config: ProjectConfig) -> list[SourceFile]: ...

    def load(self, root: str, file: SourceFile) -> IndexedFile: ...

    def head(self, root: str) -> str: ...


class GraphSource(Protocol):
    """The code graph of a checkout, from the export `[graph]` names. Raises SourceError with the reason."""

    def fingerprint(self, root: str, config: ProjectConfig) -> tuple[str, float]:
        """(hash of the export, when it was built) without parsing it."""
        ...

    def load(self, root: str, config: ProjectConfig) -> Graph: ...


class DecisionSource(Protocol):
    """The decision log of a checkout: the index and the bodies `[decisions]` names."""

    def read(self, root: str, config: ProjectConfig) -> DecisionLog: ...


class Annotator(Protocol):
    """What the project's records say about sections, e.g. the date and status of a decision."""

    def notes(self, scope: Scope, chunk_ids: Sequence[int]) -> Mapping[int, str]: ...


class SectionReader(Protocol):
    """The sections of a file as the index holds them. Owns its SQL."""

    def around(self, scope: Scope, path: str, chunk_id: int) -> tuple[Hit | None, Hit | None]:
        """The section before and the one after this one in the same file, without their text."""
        ...


class NoteStore(Protocol):
    """Session notes of a project. Owns its SQL; an expired note is never returned."""

    def purge(self) -> int:
        """Deletes the expired notes of every project; returns how many."""
        ...

    def add(self, checkout: Checkout, text: str, task: str, branch: str, commit: str,
            files: Sequence[str], days: float | None) -> Note:  # fmt: skip
        """`days` None: pinned, never expires."""
        ...

    def match(self, checkout: Checkout, query: str, min_match: float) -> list[Note]:
        """Live notes of the project whose text, task or files hold at least `min_match` of the
        question's words; best first."""
        ...


class Repository(Protocol):
    """What git says about a checkout."""

    def branch(self, root: str) -> str:
        """Empty when no branch is checked out."""
        ...

    def commit(self, root: str) -> str: ...

    def outdated(self, root: str, commit: str, files: Sequence[str]) -> str:
        """Why something written at `commit` about `files` may no longer hold here; empty when it does."""
        ...


class CodeReader(Protocol):
    """Source files of a checkout, read to look a line up; nothing of them is indexed or quoted."""

    def read(self, root: str, paths: Sequence[str]) -> Mapping[str, str | None]:
        """The text of each path that git lists in the checkout. A path that is not listed, is gone or may
        never be read is left out; one over the size limit is None."""
        ...


class IndexWriter(Protocol):
    """Owns every write to the index."""

    def register(self, root: str, head: str, config: ProjectConfig) -> Checkout: ...

    def unknown(self, checkout: Checkout, files: Sequence[SourceFile], indexer: int) -> list[SourceFile]: ...

    def store(self, checkout: Checkout, files: Sequence[IndexedFile], indexer: int) -> None: ...

    def set_listing(self, checkout: Checkout, files: Sequence[SourceFile]) -> int:
        """Makes the checkout see exactly these (path, hash) pairs; returns how many paths went away."""
        ...

    def vectors_missing(self, checkout: Checkout, provider_id: str) -> tuple[int, int]:
        """(chunk texts, files) of this checkout that have no vector from this provider."""
        ...

    def texts_without_vectors(self, checkout: Checkout, provider_id: str, limit: int) -> list[tuple[str, str]]:
        """Up to `limit` (text hash, text) pairs of this checkout with no vector from this provider."""
        ...

    def store_vectors(self, provider_id: str, vectors: Sequence[tuple[str, Sequence[float]]]) -> None: ...

    def use_graph(self, checkout: Checkout, source_hash: str | None, built_at: float | None = None) -> bool:
        """Points the checkout at the imported graph with this hash (None: at no graph); False if not imported.

        `built_at` is when the export of this checkout was built: the same export in two checkouts is one
        imported graph with two build times."""
        ...

    def graph_commit(self, checkout: Checkout) -> str | None:
        """The commit the graph this checkout sees was built at; None without a graph or when it is unknown."""
        ...

    def store_graph(self, checkout: Checkout, graph: Graph) -> None:
        """Imports the graph and points the checkout at it."""
        ...

    def use_decisions(self, checkout: Checkout, source_hash: str | None) -> bool: ...

    def store_decisions(self, checkout: Checkout, log: DecisionLog) -> None: ...
