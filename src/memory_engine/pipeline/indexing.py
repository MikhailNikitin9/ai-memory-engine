"""Freshness: bring the index in line with a checkout before answering."""

from __future__ import annotations

import time

from memory_engine.domain.config import ProjectConfig
from memory_engine.domain.models import Checkout, SyncReport
from memory_engine.errors import SourceError
from memory_engine.ports import DecisionSource, GraphSource, IndexWriter, Source

# Bump when the chunker or the identifier rules change: known files are then chunked again.
INDEXER_VERSION = 1


def sync(root: str, config: ProjectConfig, source: Source, writer: IndexWriter) -> tuple[Checkout, SyncReport]:
    started = time.perf_counter()
    checkout = writer.register(root, source.head(root), config)
    files = source.list(root, config)
    unknown = writer.unknown(checkout, files, INDEXER_VERSION)
    if unknown:
        writer.store(checkout, [source.load(root, f) for f in unknown], INDEXER_VERSION)
    removed = writer.set_listing(checkout, files)
    ms = (time.perf_counter() - started) * 1000
    return checkout, SyncReport(len(files), len(unknown), removed, ms)


def sync_graph(
    checkout: Checkout, config: ProjectConfig, source: GraphSource, writer: IndexWriter
) -> tuple[str, str | None]:
    """Imports the checkout's graph when its export changed. Returns (when it was built, why there is none)."""
    if not config.graph_path:
        writer.use_graph(checkout, None)
        return "", "no [graph] in memory.toml"
    try:
        source_hash, built_at = source.fingerprint(checkout.root, config)
        if not writer.use_graph(checkout, source_hash, built_at):
            writer.store_graph(checkout, source.load(checkout.root, config))
    except SourceError as exc:
        # Never the graph of an export that is gone or broken: the leg is named as not available instead.
        writer.use_graph(checkout, None)
        return "", str(exc)
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(built_at)), None


def sync_decisions(checkout: Checkout, config: ProjectConfig, source: DecisionSource, writer: IndexWriter) -> None:
    """Runs after `sync`: a decision points at the section that holds its body."""
    if not config.decisions_index and not config.decisions_bodies:
        writer.use_decisions(checkout, None)
        return
    log = source.read(checkout.root, config)
    if not writer.use_decisions(checkout, log.source_hash):
        writer.store_decisions(checkout, log)
