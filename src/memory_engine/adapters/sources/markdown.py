"""Source `markdown`: the documents of a checkout, as git lists them."""

from __future__ import annotations

import subprocess
from pathlib import Path

from memory_engine.adapters.sources.globs import matches
from memory_engine.domain.config import ProjectConfig
from memory_engine.domain.models import CURRENT, HISTORY, IndexedFile, SourceFile
from memory_engine.errors import SourceError
from memory_engine.pipeline.chunker import chunk_markdown
from memory_engine.pipeline.hashing import content_hash

SUFFIXES = (".md", ".markdown")
MAX_BYTES = 2_000_000
# Never indexed, whatever the project says.
NEVER = (
    ".env*", "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    ".netrc", ".npmrc", ".pypirc", ".htpasswd", "credentials", "credentials.*", "secrets", "secrets.*",
)  # fmt: skip


def _git(root: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=60, check=False)


class MarkdownSource:
    kind = "markdown"

    def __init__(self) -> None:
        self._bytes: dict[str, bytes] = {}

    def head(self, root: str) -> str:
        done = _git(root, "rev-parse", "--short", "HEAD")
        return done.stdout.decode().strip() if done.returncode == 0 else ""

    def list(self, root: str, config: ProjectConfig) -> list[SourceFile]:
        done = _git(root, "ls-files", "-co", "--exclude-standard", "-z", "--", *config.roots)
        if done.returncode != 0:
            raise SourceError(f"{root} is not a git checkout: {done.stderr.decode().strip()[:200]}")
        base = Path(root)
        files: list[SourceFile] = []
        for path in sorted(set(done.stdout.decode("utf-8", "surrogateescape").split("\0"))):
            if not path.lower().endswith(SUFFIXES):
                continue
            if matches(path, NEVER) or matches(path, config.never) or matches(path, config.exclude):
                continue
            full = base / path
            if full.is_symlink() or not full.is_file() or full.stat().st_size > MAX_BYTES:
                continue
            data = full.read_bytes()
            self._bytes[path] = data
            status = HISTORY if matches(path, config.history) else CURRENT
            files.append(SourceFile(path=path, hash=content_hash(data), kind=self.kind, status=status))
        return files

    def load(self, root: str, file: SourceFile) -> IndexedFile:
        # The bytes hashed in list() are the bytes chunked here, even if the file changed in between.
        data = self._bytes[file.path]
        return IndexedFile(file, tuple(chunk_markdown(data.decode("utf-8", "replace").replace("\x00", ""))))
