"""Vectors for the meaning leg: a few new sections inline, the rest in the background."""

from __future__ import annotations

import threading

from memory_engine.domain.models import Checkout
from memory_engine.errors import LegUnavailable
from memory_engine.ports import EmbeddingProvider, IndexWriter

INLINE_LIMIT = 20
BATCH = 16


class VectorIndexer:
    def __init__(self, provider: EmbeddingProvider, writer: IndexWriter, *, inline_limit: int = INLINE_LIMIT) -> None:
        self.provider = provider
        self.writer = writer
        self.inline_limit = inline_limit
        self._lock = threading.Lock()
        self._inline = threading.Lock()
        self._running: dict[int, threading.Thread] = {}
        self._failed: dict[int, str] = {}

    def _embed(self, checkout: Checkout, limit: int) -> int:
        rows = self.writer.texts_without_vectors(checkout, self.provider.id, limit)
        if rows:
            vectors = self.provider.embed_documents([text for _, text in rows])
            self.writer.store_vectors(self.provider.id, [(h, v) for (h, _), v in zip(rows, vectors, strict=True)])
        return len(rows)

    def _work(self, checkout: Checkout) -> None:
        try:
            while self._embed(checkout, BATCH):
                pass
        except LegUnavailable as exc:
            self._failed[checkout.id] = str(exc)
        except Exception as exc:  # a background thread has nobody to raise to: keep the reason for the answer
            self._failed[checkout.id] = f"{type(exc).__name__}: {exc}"
        finally:
            with self._lock:
                self._running.pop(checkout.id, None)

    def indexing(self, checkout_id: int) -> bool:
        with self._lock:
            return checkout_id in self._running

    def wait(self, checkout_id: int, timeout: float | None = None) -> None:
        with self._lock:
            thread = self._running.get(checkout_id)
        if thread is not None:
            thread.join(timeout)

    def ensure(self, checkout: Checkout) -> str | None:
        """Embeds what is missing; returns what the answer must say when vectors are still missing."""
        chunks, files = self.writer.vectors_missing(checkout, self.provider.id)
        if not chunks:
            return None
        if chunks <= self.inline_limit:
            try:
                with self._inline:
                    self._embed(checkout, self.inline_limit)
                return None
            except LegUnavailable as exc:
                return f"{chunks} sections in {files} files have no vector: {exc}"
        with self._lock:
            failed = self._failed.pop(checkout.id, None)
            if checkout.id not in self._running:
                thread = threading.Thread(target=self._work, args=(checkout,), name="vectors", daemon=True)
                self._running[checkout.id] = thread
                thread.start()
        if failed:
            return f"{chunks} sections in {files} files have no vector: {failed}"
        return f"still indexing {files} files ({chunks} sections have no vector yet); meaning search covers the rest"
