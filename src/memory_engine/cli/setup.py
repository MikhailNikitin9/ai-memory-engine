"""`mem setup` — the only command that uses the network.

It installs what the service needs and cannot make itself: the database image, llama.cpp, the embedding
model and the reranker, each from its official source at a pinned revision with a verified hash. The Python
environment is installed by `bin/mem setup` from the lock file just before this runs.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from memory_engine.adapters.llamacpp import install
from memory_engine.adapters.llamacpp.check import CARD_TOLERANCE, card_check, rerank_check, rerank_right
from memory_engine.adapters.llamacpp.embedding import LlamaEmbeddingProvider
from memory_engine.adapters.llamacpp.reranker import LlamaReranker
from memory_engine.errors import EngineError, LegUnavailable
from memory_engine.settings import Settings


def _progress(total: int) -> Callable[[int], None]:
    shown = [-1]

    def show(done: int) -> None:
        percent = done * 100 // total
        if percent != shown[0] and sys.stderr.isatty():
            shown[0] = percent
            print(f"\r          {percent:>3}% of {total / 1_048_576:.0f} MB", end="", file=sys.stderr, flush=True)
            if percent == 100:
                print(file=sys.stderr)

    return show


def _run(command: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(command, capture_output=True, check=False, env=env)
    except OSError as exc:
        raise EngineError(f"{command[0]}: {exc}") from exc


def _database_image(home: Path, download: bool) -> bool:
    env = {**os.environ, "MEMORY_ENGINE_DB_PASSWORD": "unused"}
    listed = _run(["docker", "compose", "-f", str(home / "compose.yml"), "config", "--images"], env)
    if listed.returncode != 0:
        raise EngineError("docker compose is required: " + listed.stderr.decode().strip()[-200:])
    ok = True
    for image in listed.stdout.decode().split():
        if _run(["docker", "image", "inspect", image]).returncode == 0:
            print(f"database  image {image}: present")
        elif not download:
            print(f"database  image {image}: MISSING")
            ok = False
        else:
            print(f"database  image {image}: pulling ...")
            pulled = _run(["docker", "pull", "--quiet", image])
            if pulled.returncode != 0:
                raise EngineError(f"docker pull {image} failed: " + pulled.stderr.decode().strip()[-200:])
    return ok


def cmd_setup(args: argparse.Namespace, _client: object = None) -> int:
    settings = Settings()
    conf = settings.config_dir
    conf.mkdir(mode=0o700, parents=True, exist_ok=True)
    download = not args.check
    ok = _database_image(settings.home, download)

    models = (install.EMBEDDING, install.RERANKER)
    if download:
        item = install.llama_download()
        server, fetched = install.install_llama(conf, _progress(item.size))
        print(f"llama.cpp {install.LLAMA_TAG}: {'downloaded, SHA-256 verified' if fetched else 'present'} · {server}")
        for model in models:
            path, fetched = install.install_model(conf, model, _progress(model.download.size))
            print(f"model     {model.file} @ {model.revision[:12]}: "
                  f"{'downloaded' if fetched else 'present'}, SHA-256 verified · {path}")  # fmt: skip
    else:
        found = install.llama_server(conf)
        print(f"llama.cpp {install.LLAMA_TAG}: {found or 'MISSING'}")
        good = found is not None
        for model in models:
            path = install.model_path(conf, model)
            verified = path.is_file() and install.sha256_of(path) == model.download.sha256
            print(f"model     {model.file} @ {model.revision[:12]}: "
                  f"{'SHA-256 verified' if verified else 'MISSING'} · {path}")  # fmt: skip
            good = good and verified
        if not good:
            print("mem setup --check: not installed; run `mem setup`", file=sys.stderr)
            return 1

    provider = LlamaEmbeddingProvider(conf, install.EMBEDDING)
    try:
        rows = card_check(provider)
    finally:
        provider.close()
    worst = max(abs(got - want) for _, got, want in rows)
    for label, got, want in rows:
        print(f"check     {label}: {got:.4f} (model card {want:.4f})")
    passed = worst <= CARD_TOLERANCE
    print(f"check     model card similarities reproduced within {worst:.4f} "
          f"(allowed {CARD_TOLERANCE}): {'pass' if passed else 'FAIL'}")  # fmt: skip
    if not passed:
        print("mem setup: the model does not reproduce its card; meaning search must not be trusted",
              file=sys.stderr)  # fmt: skip

    reranker = LlamaReranker(conf)
    try:
        pairs = rerank_check(reranker)
        ranked = all(rerank_right(score, relevant) for _, score, relevant in pairs)
    except LegUnavailable as exc:
        print(f"check     reranker: {exc}")
        pairs, ranked = [], False
    finally:
        reranker.close()
    for label, score, relevant in pairs:
        print(f"check     reranker, {label}: {score:.4f} ({'its own document' if relevant else 'the other document'}"
              f"{'' if rerank_right(score, relevant) else ' — WRONG SIDE'})")  # fmt: skip
    print(f"check     reranker tells a query's own document from the other: {'pass' if ranked else 'FAIL'}")
    if not ranked:
        print("mem setup: the reranker does not tell relevant from irrelevant; `rerank` must not be trusted",
              file=sys.stderr)  # fmt: skip
    return 0 if ok and passed and ranked else 1
