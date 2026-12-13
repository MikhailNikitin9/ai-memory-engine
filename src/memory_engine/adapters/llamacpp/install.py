"""What `mem setup` installs for meaning search: pinned sources, file hashes, and where the files live.

The only module that downloads anything; it is called from `mem setup` and nowhere else.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import tarfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from memory_engine.errors import EngineError

LLAMA_TAG = "b12977"  # the build behind the stable llama.cpp release v1.1.1
_LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/{tag}/llama-{tag}-bin-{platform}.tar.gz"
# (system, machine) -> (asset platform, archive SHA-256, archive bytes)
_LLAMA_BUILDS = {
    ("Darwin", "arm64"): ("macos-arm64", "3eca6041c3a4e1a42c56136c34b88c55f5dc52028b8947f3e688548de1d7b1c9", 17066377),
    ("Darwin", "x86_64"): ("macos-x64", "3c8fd1a9910907f13bb47481499222bad2ad47d23772347cb1c16663ace83a0f", 12780508),
    ("Linux", "x86_64"): ("ubuntu-x64", "59087e9af2e630a53bc41949c297b69a34d8c2b5aa6b60e1aa1fe11804d0a76b", 23770604),
    ("Linux", "aarch64"): (
        "ubuntu-arm64", "529eec8ca95e3efda5bfe0adc5d9b14ea034dfeb43d6916028f75e74aa071b8d", 19314037,
    ),
}


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class ModelFile:
    name: str  # goes into the provider id
    revision: str
    quantisation: str
    dimension: int  # of its vectors; 0 for a model that gives scores
    file: str
    download: Download


EMBEDDING = ModelFile(
    name="qwen3-embedding-0.6b",
    revision="370f27d7550e0def9b39c1f16d3fbaa13aa67728",
    quantisation="Q8_0",
    dimension=1024,
    file="Qwen3-Embedding-0.6B-Q8_0.gguf",
    download=Download(
        url="https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/"
        "370f27d7550e0def9b39c1f16d3fbaa13aa67728/Qwen3-Embedding-0.6B-Q8_0.gguf",
        sha256="06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439",
        size=639150592,
    ),
)

RERANKER = ModelFile(
    name="qwen3-reranker-0.6b",
    revision="a02f48bb4f057028298c21fa033da2b30d7742d5",
    quantisation="Q8_0",
    dimension=0,
    file="qwen3-reranker-0.6b-q8_0.gguf",
    download=Download(
        url="https://huggingface.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF/resolve/"
        "a02f48bb4f057028298c21fa033da2b30d7742d5/qwen3-reranker-0.6b-q8_0.gguf",
        sha256="22c9979ce4fbcdc5acdc310c6641c32797eff1aa980b8f7a2db8a8ea23429a48",
        size=639153184,
    ),
)


def llama_download() -> Download:
    key = (platform.system(), platform.machine())
    if key not in _LLAMA_BUILDS:
        raise EngineError(f"no pinned llama.cpp build for {key[0]} {key[1]}")
    name, sha256, size = _LLAMA_BUILDS[key]
    return Download(_LLAMA_URL.format(tag=LLAMA_TAG, platform=name), sha256, size)


def model_path(config_dir: Path, model: ModelFile = EMBEDDING) -> Path:
    return config_dir / "models" / model.file


def llama_dir(config_dir: Path) -> Path:
    return config_dir / "llama.cpp" / LLAMA_TAG


def llama_server(config_dir: Path) -> Path | None:
    """The installed `llama-server`, or None. A folder exists only after its archive passed the hash check."""
    found = sorted(llama_dir(config_dir).rglob("llama-server"))
    return found[0] if found else None


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def fetch(item: Download, target: Path, progress: Callable[[int], None] | None = None) -> bool:
    """Puts the file at `target` if it is not there with the pinned hash; returns whether it downloaded.

    A download whose hash differs from the pin is deleted and never used.
    """
    if target.is_file() and target.stat().st_size == item.size and sha256_of(target) == item.sha256:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    done = 0
    request = urllib.request.Request(item.url, headers={"User-Agent": "memory-engine-setup"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, part.open("wb") as out:
            while block := response.read(1 << 20):
                out.write(block)
                digest.update(block)
                done += len(block)
                if progress:
                    progress(done)
    except OSError as exc:
        part.unlink(missing_ok=True)
        raise EngineError(f"download failed: {item.url}: {exc}") from exc
    if digest.hexdigest() != item.sha256:
        part.unlink(missing_ok=True)
        raise EngineError(
            f"{item.url}: SHA-256 is {digest.hexdigest()}, the pinned one is {item.sha256}; nothing was installed"
        )
    os.replace(part, target)
    return True


def install_llama(config_dir: Path, progress: Callable[[int], None] | None = None) -> tuple[Path, bool]:
    """Returns the `llama-server` path and whether it was downloaded now."""
    existing = llama_server(config_dir)
    if existing is not None:
        return existing, False
    item = llama_download()
    folder = llama_dir(config_dir)
    archive = folder.parent / f"{LLAMA_TAG}.tar.gz"
    fetch(item, archive, progress)
    unpacking = folder.with_name(folder.name + ".unpacking")
    shutil.rmtree(unpacking, ignore_errors=True)
    unpacking.mkdir(parents=True)
    with tarfile.open(archive) as tar:
        tar.extractall(unpacking, filter="data")
    os.replace(unpacking, folder)
    archive.unlink()
    server = llama_server(config_dir)
    if server is None:
        shutil.rmtree(folder, ignore_errors=True)
        raise EngineError(f"{item.url}: the archive holds no llama-server")
    return server, True


def install_model(config_dir: Path, model: ModelFile = EMBEDDING,
                  progress: Callable[[int], None] | None = None) -> tuple[Path, bool]:  # fmt: skip
    path = model_path(config_dir, model)
    return path, fetch(model.download, path, progress)
