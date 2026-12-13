"""Meaning search without a model: fusion with the word legs, vectors, the model process, the installer."""

from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from conftest import FIXTURES
from fakes import FakeEmbedder
from memory_engine.adapters import project_config
from memory_engine.adapters.llamacpp import install
from memory_engine.adapters.llamacpp.embedding import MAX_CHARS, QUERY_TASK, LlamaEmbeddingProvider, instructed
from memory_engine.adapters.llamacpp.server import ModelServer
from memory_engine.domain.config import preset, with_options
from memory_engine.domain.models import Checkout, Hit, Scope, SyncReport
from memory_engine.errors import EngineError, LegUnavailable
from memory_engine.pipeline.search import search
from memory_engine.pipeline.stats import SHARE_URL
from memory_engine.pipeline.vectors import VectorIndexer

CHECKOUT = Checkout(1, 1, "p", "/tmp/p", "abc")
FAKE_SERVER = FIXTURES / "bin" / "fake_model_server.py"


def hit(n: int, leg: str, match: float = 1.0) -> Hit:
    return Hit(chunk_id=n, path="a.md", line_start=n, line_end=n + 5, heading_trail=f"Doc > S{n}", text="text",
               status="current", leg=leg, score=1.0, match=match)  # fmt: skip


class Leg:
    def __init__(self, name: str, hits: list[Hit], error: str | None = None) -> None:
        self.name, self.hits, self.error = name, hits, error

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        if self.error:
            raise LegUnavailable(self.error)
        return self.hits[:k]


def test_meaning_and_word_legs_are_fused() -> None:
    legs = {"fulltext": Leg("fulltext", [hit(1, "fulltext"), hit(2, "fulltext")]),
            "exact": Leg("exact", []),
            "semantic": Leg("semantic", [hit(3, "semantic"), hit(2, "semantic")])}  # fmt: skip
    answer = search("q", Scope(CHECKOUT), preset(), legs, {}, SyncReport(1, 0, 0, 1.0))
    assert [(f.heading_trail, f.legs) for f in answer.fragments] == [
        ("Doc > S2", ("fulltext", "semantic")), ("Doc > S1", ("fulltext",)), ("Doc > S3", ("semantic",)),
    ]  # fmt: skip
    assert set(answer.leg_ms) == {"fulltext", "exact", "semantic"} and set(answer.missing) == {"graph", "rerank"}


def test_a_meaning_leg_that_cannot_run_is_named_and_the_word_legs_answer() -> None:
    legs = {"fulltext": Leg("fulltext", [hit(1, "fulltext")]),
            "semantic": Leg("semantic", [], error="no embedding model installed; run `mem setup`")}  # fmt: skip
    answer = search("q", Scope(CHECKOUT), with_options(preset(), detail="full"), legs, {}, SyncReport(1, 0, 0, 1.0))
    assert [f.heading_trail for f in answer.fragments] == ["Doc > S1"]
    assert "semantic (no embedding model installed; run `mem setup`)" in answer.text.splitlines()[2]
    assert "semantic" not in answer.leg_ms


def test_a_leg_on_an_incomplete_index_says_so() -> None:
    legs = {"fulltext": Leg("fulltext", [hit(1, "fulltext")]), "semantic": Leg("semantic", [hit(2, "semantic")])}
    answer = search("q", Scope(CHECKOUT), preset(), legs, {}, SyncReport(1, 0, 0, 1.0),
                    {"semantic": "still indexing 3 files"})  # fmt: skip
    assert "semantic (still indexing 3 files)" in answer.text and "semantic" in answer.leg_ms
    assert len(answer.fragments) == 2


class MemoryWriter:
    """The vector part of `IndexWriter`, in memory."""

    def __init__(self, texts: int) -> None:
        self.texts = {f"h{n:03}": f"text number {n}" for n in range(texts)}
        self.vectors: dict[str, Sequence[float]] = {}

    def vectors_missing(self, checkout: Checkout, provider_id: str) -> tuple[int, int]:
        left = len(self.texts) - len(self.vectors)
        return left, min(left, 2)

    def texts_without_vectors(self, checkout: Checkout, provider_id: str, limit: int) -> list[tuple[str, str]]:
        return [(h, t) for h, t in self.texts.items() if h not in self.vectors][:limit]

    def store_vectors(self, provider_id: str, vectors: Sequence[tuple[str, Sequence[float]]]) -> None:
        self.vectors.update(vectors)


def test_a_few_new_sections_are_embedded_before_answering() -> None:
    writer, provider = MemoryWriter(20), FakeEmbedder()
    indexer = VectorIndexer(provider, writer)  # type: ignore[arg-type]
    assert indexer.ensure(CHECKOUT) is None
    assert len(writer.vectors) == 20 and provider.documents == 20
    assert indexer.ensure(CHECKOUT) is None and provider.documents == 20  # nothing is embedded twice


def test_many_new_sections_are_embedded_in_the_background_and_the_answer_says_so() -> None:
    writer, provider = MemoryWriter(50), FakeEmbedder()
    indexer = VectorIndexer(provider, writer)  # type: ignore[arg-type]
    note = indexer.ensure(CHECKOUT)
    assert note is not None and note.startswith("still indexing 2 files (50 sections have no vector yet)")
    indexer.wait(CHECKOUT.id, 10)
    assert len(writer.vectors) == 50
    assert indexer.ensure(CHECKOUT) is None


def test_missing_vectors_are_reported_when_the_model_cannot_run() -> None:
    provider = FakeEmbedder()
    provider.broken = "the model server did not start"
    few = VectorIndexer(provider, MemoryWriter(3))  # type: ignore[arg-type]
    assert few.ensure(CHECKOUT) == "3 sections in 2 files have no vector: the model server did not start"
    many = VectorIndexer(provider, MemoryWriter(40))  # type: ignore[arg-type]
    many.ensure(CHECKOUT)
    many.wait(CHECKOUT.id, 10)
    assert many.ensure(CHECKOUT) == "40 sections in 2 files have no vector: the model server did not start"


def test_query_instruction_is_the_one_of_the_plan() -> None:
    assert instructed(QUERY_TASK, "why?") == (
        "Instruct: Given a question about a software project, retrieve the section that answers it\nQuery: why?"
    )


def test_query_instruction_carries_nothing_of_the_project(tmp_path: Path) -> None:
    provider = LlamaEmbeddingProvider(tmp_path)
    provider.model = install.ModelFile("fake", "0" * 40, "none", 8, "none", install.EMBEDDING.download)
    seen: list[str] = []

    class Recorder:
        def request(self, path: str, body: dict[str, list[str]]) -> dict[str, list[dict[str, object]]]:
            seen.extend(body["input"])
            return {"data": [{"index": 0, "embedding": [1.0] * 8}]}

        def close(self) -> None:
            pass

    provider.server = Recorder()  # type: ignore[assignment]
    provider.embed_query("why?")
    provider.embed_documents(["a section"])
    assert seen == [instructed(QUERY_TASK, "why?"), "a section"]  # documents carry no prefix


def test_description_in_memory_toml_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "memory.toml").write_text('[project]\nname = "lending"\ndescription = "a book lending service"\n')
    config = project_config.load(tmp_path)
    assert config.name == "lending" and not hasattr(config, "description")


def test_provider_without_installed_model_names_the_fix(tmp_path: Path) -> None:
    provider = LlamaEmbeddingProvider(tmp_path)
    assert not provider.installed()
    assert provider.id == "qwen3-embedding-0.6b@370f27d7550e:Q8_0:1024"
    with pytest.raises(LegUnavailable, match="mem setup"):
        provider.embed_query("anything")


def fake_server(idle_seconds: float, tmp_path: Path, *extra: str) -> ModelServer:
    return ModelServer(lambda port: [sys.executable, str(FAKE_SERVER), "--port", str(port), *extra],
                       idle_seconds=idle_seconds, pid_file=tmp_path / "model.pid")  # fmt: skip


def alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_model_process_starts_on_first_use_and_stops_when_idle(tmp_path: Path) -> None:
    server = fake_server(1.5, tmp_path)
    try:
        assert not server.running and server.loads == 0  # nothing starts before the first request
        assert len(server.request("/v1/embeddings", {"input": ["one"]})["data"]) == 1
        pid = server.pid
        assert pid is not None and alive(pid) and (tmp_path / "model.pid").read_text().strip() == str(pid)
        deadline = time.monotonic() + 10
        while server.running and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not server.running and server.unloads == 1 and not (tmp_path / "model.pid").exists()
        deadline = time.monotonic() + 5
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not alive(pid)
        server.request("/v1/embeddings", {"input": ["two"]})  # the next use starts it again
        assert server.running and server.loads == 2 and server.pid != pid
    finally:
        server.close()
    assert not server.running


def test_model_process_stays_while_it_is_used(tmp_path: Path) -> None:
    server = fake_server(2.0, tmp_path)
    try:
        for _ in range(8):
            server.request("/v1/embeddings", {"input": ["x"]})
            time.sleep(0.3)
        assert server.loads == 1 and server.unloads == 0
    finally:
        server.close()


def test_a_text_longer_than_the_context_is_cut_not_dropped(tmp_path: Path) -> None:
    provider = LlamaEmbeddingProvider(tmp_path)
    provider.model = install.ModelFile("fake", "0" * 40, "none", 8, "none", install.EMBEDDING.download)
    provider.server = fake_server(30, tmp_path, "--max-chars", "1000")
    try:
        short, long = provider.embed_documents(["a" * 100, "b" * 3000])
        # The fake puts the length it saw into the first component: 3000 was halved twice to 750.
        assert round(long[0] / long[1]) == 750 and round(short[0] / short[1]) == 100
        assert MAX_CHARS >= 2000  # an ordinary section (up to 2 000 characters) is never cut
    finally:
        provider.close()


def test_download_is_kept_only_with_the_pinned_hash(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"model bytes" * 100)
    good = install.Download(source.as_uri(), hashlib.sha256(source.read_bytes()).hexdigest(), source.stat().st_size)
    target = tmp_path / "models" / "file.bin"
    assert install.fetch(good, target) is True and target.read_bytes() == source.read_bytes()
    source.unlink()
    assert install.fetch(good, target) is False  # present with the right hash: nothing is fetched

    source.write_bytes(b"tampered")
    other = tmp_path / "models" / "other.bin"
    with pytest.raises(EngineError, match="SHA-256"):
        install.fetch(good, other)
    assert not other.exists() and not other.with_name("other.bin.part").exists()


def test_pins_are_complete() -> None:
    model = install.EMBEDDING
    assert model.revision in model.download.url and len(model.download.sha256) == 64 and model.dimension == 1024
    reranker = install.RERANKER
    assert reranker.revision in reranker.download.url and reranker.download.url.endswith(reranker.file)
    assert len(reranker.download.sha256) == 64 and reranker.download.size > 0
    assert install.LLAMA_TAG in install.llama_download().url and len(install.llama_download().sha256) == 64
    for url in (model.download.url, reranker.download.url, install.llama_download().url):
        assert url.startswith(("https://huggingface.co/Qwen/", "https://huggingface.co/ggml-org/",
                               "https://github.com/ggml-org/llama.cpp/releases/"))  # fmt: skip


def test_only_setup_uses_the_network() -> None:
    root = Path(__file__).parent.parent
    up = (root / "bin" / "up").read_text()
    assert "uv sync" not in up and "--pull never" in up and "docker pull" not in up
    for path in (root / "src" / "memory_engine").rglob("*.py"):
        text = path.read_text()
        if path.name in ("install.py", "setup.py"):
            continue
        # The share link of `mem stats --share` is printed for the user to open; the engine never requests it.
        text = text.replace(f'SHARE_URL = "{SHARE_URL}"', "")
        assert "https://" not in text and "docker pull" not in text and "uv sync" not in text, path.name
