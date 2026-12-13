"""What git says about a checkout: branch, commit, and whether files changed since a commit."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

UNKNOWN_COMMIT = "its commit is unknown"
NOT_IN_HISTORY = "its commit is not in the history of this checkout"


def _git(root: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=60, check=False)


class GitRepository:
    def branch(self, root: str) -> str:
        done = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
        return done.stdout.decode().strip() if done.returncode == 0 else ""

    def commit(self, root: str) -> str:
        done = _git(root, "rev-parse", "--verify", "-q", "HEAD")
        return done.stdout.decode().strip() if done.returncode == 0 else ""

    def outdated(self, root: str, commit: str, files: Sequence[str]) -> str:
        if not commit:
            return UNKNOWN_COMMIT
        code = _git(root, "merge-base", "--is-ancestor", commit, "HEAD").returncode
        if code != 0:
            return NOT_IN_HISTORY if code == 1 else UNKNOWN_COMMIT
        if not files:
            return ""
        # Against the working tree, so an edit not committed yet counts.
        done = _git(root, "diff", "--name-only", "-z", commit, "--", *files)
        if done.returncode != 0:
            return UNKNOWN_COMMIT
        changed = [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]
        if not changed:
            return ""
        more = f" and {len(changed) - 2} more" if len(changed) > 2 else ""
        return f"{', '.join(changed[:2])}{more} changed since"
