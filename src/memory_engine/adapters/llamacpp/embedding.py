"""`EmbeddingProvider` on llama.cpp: a local `llama-server` in embedding mode."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from memory_engine.adapters.llamacpp import install
from memory_engine.adapters.llamacpp.server import HOST, ModelRequestError, ModelServer
from memory_engine.errors import LegUnavailable

# One text for every project: a project's own description in here pulled its overview sections into every answer.
QUERY_TASK = "Given a question about a software project, retrieve the section that answers it"
# Tokens one text may take. A longer text is cut: the vector then describes its beginning.
CONTEXT_TOKENS = 2048
# One slot: a second one adds about 230 MB and no speed on the machine this was measured on.
SLOTS = 1
MAX_CHARS = 6000
MIN_CHARS = 200
# Small requests, so a question waits behind at most a few sections while a first index is running.
BATCH = 4


def instructed(task: str, query: str) -> str:
    return f"Instruct: {task}\nQuery: {query}"


def _normalised(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


class LlamaEmbeddingProvider:
    def __init__(self, config_dir: Path, model: install.ModelFile = install.EMBEDDING, *,
                 idle_seconds: float = 900.0, track_pid: bool = False) -> None:  # fmt: skip
        self.model = model
        self._config_dir = config_dir
        token = config_dir / "token"
        self.server = ModelServer(
            self._command,
            idle_seconds=idle_seconds,
            pid_file=config_dir / "embedding.pid" if track_pid else None,
            log_file=config_dir / "embedding.log",
            api_key=token.read_text().strip() if token.is_file() else None,
        )

    @property
    def id(self) -> str:
        m = self.model
        return f"{m.name}@{m.revision[:12]}:{m.quantisation}:{m.dimension}"

    def installed(self) -> bool:
        return install.llama_server(self._config_dir) is not None and install.model_path(
            self._config_dir, self.model
        ).is_file()

    def _command(self, port: int) -> list[str]:
        binary = install.llama_server(self._config_dir)
        model = install.model_path(self._config_dir, self.model)
        if binary is None or not model.is_file():
            raise LegUnavailable("no embedding model installed; run `mem setup`")
        command = [
            str(binary), "--model", str(model), "--host", HOST, "--port", str(port),
            "--embedding", "--pooling", "last",
            "--ctx-size", str(CONTEXT_TOKENS * SLOTS), "--parallel", str(SLOTS),
            "--batch-size", str(CONTEXT_TOKENS), "--ubatch-size", str(CONTEXT_TOKENS),
            "--n-gpu-layers", "99", "--cache-ram", "0",
            "--no-ui", "--no-slots", "--offline", "--log-verbosity", "2",
        ]  # fmt: skip
        token = self._config_dir / "token"
        if not token.is_file():
            raise LegUnavailable("no service token; the model server never starts without a key — run `bin/up`")
        command += ["--api-key-file", str(token)]
        return command

    def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            data = self.server.request("/v1/embeddings", {"input": list(texts)})["data"]
        except ModelRequestError as exc:
            if len(texts) > 1:
                return [self._embed([t])[0] for t in texts]
            if len(texts[0]) <= MIN_CHARS:
                raise LegUnavailable(f"the embedding model refused a text: {exc}") from exc
            return self._embed([texts[0][: len(texts[0]) // 2]])
        vectors = [_normalised(item["embedding"]) for item in sorted(data, key=lambda item: item["index"])]
        if len(vectors) != len(texts) or any(len(v) != self.model.dimension for v in vectors):
            raise LegUnavailable("the embedding model returned vectors of an unexpected shape")
        return vectors

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            out.extend(self._embed([t[:MAX_CHARS] for t in texts[i : i + BATCH]]))
        return out

    def embed_task(self, task: str, query: str) -> list[float]:
        return self._embed([instructed(task, query)[:MAX_CHARS]])[0]

    def embed_query(self, query: str) -> list[float]:
        return self.embed_task(QUERY_TASK, query)

    def close(self) -> None:
        self.server.close()
