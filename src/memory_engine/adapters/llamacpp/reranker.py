"""`Reranker` on llama.cpp: a local `llama-server` in reranking mode."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from memory_engine.adapters.llamacpp import install
from memory_engine.adapters.llamacpp.server import HOST, ModelRequestError, ModelServer
from memory_engine.errors import LegUnavailable

# Tokens one question with one candidate may take: the model's prompt, the question, the candidate.
CONTEXT_TOKENS = 2048
SLOTS = 1


class LlamaReranker:
    """Scores are the model's probability of "yes" to "does this text answer the question", 0..1.

    The prompt is the one of the model card: this `llama-server` build takes it from the model file
    (system text, `<Instruct>`, `<Query>`, `<Document>`, with the card's own general instruction).
    """

    def __init__(self, config_dir: Path, model: install.ModelFile = install.RERANKER, *,
                 idle_seconds: float = 900.0, track_pid: bool = False) -> None:  # fmt: skip
        self.model = model
        self._config_dir = config_dir
        token = config_dir / "token"
        self.server = ModelServer(
            self._command,
            idle_seconds=idle_seconds,
            pid_file=config_dir / "reranker.pid" if track_pid else None,
            log_file=config_dir / "reranker.log",
            api_key=token.read_text().strip() if token.is_file() else None,
        )

    @property
    def id(self) -> str:
        m = self.model
        return f"{m.name}@{m.revision[:12]}:{m.quantisation}"

    def installed(self) -> bool:
        return install.llama_server(self._config_dir) is not None and install.model_path(
            self._config_dir, self.model
        ).is_file()

    def _command(self, port: int) -> list[str]:
        binary = install.llama_server(self._config_dir)
        model = install.model_path(self._config_dir, self.model)
        if binary is None or not model.is_file():
            raise LegUnavailable("no reranker installed; run `mem setup`")
        command = [
            str(binary), "--model", str(model), "--host", HOST, "--port", str(port),
            "--reranking",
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

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        try:
            results = self.server.request("/v1/rerank", {"query": query, "documents": list(texts)})["results"]
            scores = {int(r["index"]): float(r["relevance_score"]) for r in results}
        except ModelRequestError as exc:
            raise LegUnavailable(f"the reranker refused the request: {exc}") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise LegUnavailable(f"the reranker returned an unexpected answer: {exc!r}") from exc
        if sorted(scores) != list(range(len(texts))):
            raise LegUnavailable("the reranker did not score every candidate")
        return [scores[i] for i in range(len(texts))]

    def close(self) -> None:
        self.server.close()
