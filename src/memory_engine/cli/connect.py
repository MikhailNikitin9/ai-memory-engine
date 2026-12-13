"""`mem connect`: looks at a project and prints what its agent should do. Reads only; changes nothing."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from memory_engine.adapters import project_config
from memory_engine.adapters.sources.globs import matches
from memory_engine.adapters.sources.markdown import NEVER, SUFFIXES
from memory_engine.cli.client import Client, ServiceDown
from memory_engine.errors import EngineError
from memory_engine.pipeline import connect
from memory_engine.pipeline.tokens import estimate_tokens

RULES_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
RULES_FOLDER = ".cursor/rules"
MCP_FILE = ".mcp.json"
# Not the project's own documents when there is no git to say what is ignored.
DEPENDENCIES = frozenset({"node_modules", "vendor", "venv", "env", "site-packages", "dist", "build", "target",
                          "__pycache__"})  # fmt: skip
MAX_RULES_BYTES = 20_000_000


def ask_claude(args: list[str], cwd: str) -> int | None:
    """Exit code of `claude <args>` run in `cwd`; None without the program, negative when it gave no answer.

    The only place that starts `claude`, and only with arguments that read.
    """
    program = shutil.which("claude")
    if program is None:
        return None
    try:
        done = subprocess.run([program, *args], cwd=cwd, capture_output=True, timeout=30, check=False,
                              stdin=subprocess.DEVNULL)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return -1
    return done.returncode


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    # --no-optional-locks: `git status` would otherwise refresh .git/index, and this command only reads.
    return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, timeout=60,
                          check=False)  # fmt: skip


def _markdown(root: Path, git: bool) -> list[str]:
    if git:
        done = _git(root, "ls-files", "-co", "--exclude-standard", "-z")
        paths = done.stdout.decode("utf-8", "surrogateescape").split("\0") if done.returncode == 0 else []
    else:
        paths = []
        for folder, folders, names in os.walk(root):
            folders[:] = sorted(d for d in folders if not d.startswith(".") and d not in DEPENDENCIES)
            paths += [(Path(folder) / name).relative_to(root).as_posix() for name in names]
    return sorted({p for p in paths if p.lower().endswith(SUFFIXES) and not p.startswith(".")
                   and not matches(p, NEVER) and connect.plain(p) and not p.startswith(":")})  # fmt: skip


def _mentions(path: Path) -> bool:
    try:
        return path.stat().st_size <= MAX_RULES_BYTES and connect.TOOL.encode() in path.read_bytes()
    except OSError:
        return False


def _rules(root: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    found, mention = [], []
    for name in RULES_FILES:
        if (root / name).is_file():
            found.append(name)
            if _mentions(root / name):
                mention.append(name)
    folder = root / RULES_FOLDER
    if folder.is_dir():
        found.append(RULES_FOLDER + "/")
        mention += [f"{RULES_FOLDER}/{p.name}" for p in sorted(folder.iterdir())
                    if p.is_file() and connect.plain(p.name) and _mentions(p)]  # fmt: skip
    return tuple(found), tuple(mention)


def _memory_folder(root: Path, git: bool, settings: Path | None) -> str:
    folder = root / project_config.FOLDER
    if settings is not None and settings.parent != folder and not folder.exists():
        return "not used"
    if not git:
        return "no git"
    if _git(root, "ls-files", "--", project_config.FOLDER).stdout.strip():
        return "tracked"
    ignored = _git(root, "check-ignore", "-q", f"{project_config.FOLDER}/{project_config.FILE_NAME}")
    return "ignored" if ignored.returncode == 0 else "visible"


def _in_mcp_file(root: Path) -> bool:
    try:
        servers = json.loads((root / MCP_FILE).read_text(encoding="utf-8")).get("mcpServers")
    except (OSError, ValueError, AttributeError, RecursionError):
        return False
    entry = servers.get("memory") if isinstance(servers, dict) else None
    return isinstance(entry, dict) and isinstance(entry.get("command") or entry.get("url"), str)


def scan(path: str | None, client: Client) -> connect.Findings:
    start = Path(path or Path.cwd()).expanduser().resolve()
    if not start.is_dir():
        raise EngineError(f"{start} is not a folder")
    top = _git(start, "rev-parse", "--show-toplevel")
    git = top.returncode == 0
    root = Path(top.stdout.decode("utf-8", "surrogateescape").removesuffix("\n")) if git else start

    settings = project_config.settings_file(root)
    # A proposed name must load as TOML and stay on one line.
    name, error = "".join(c if c.isprintable() else "-" for c in root.name), None
    if settings is not None:
        try:
            name = project_config.load(root).name
        except EngineError as exc:
            error = str(exc)

    markdown = _markdown(root, git)
    folders = Counter(p.split("/", 1)[0] for p in markdown if "/" in p)
    rules_files, rules_mention = _rules(root)
    exclude = _git(root, "rev-parse", "--git-path", "info/exclude").stdout.decode().strip() if git else ""

    code = ask_claude(["mcp", "get", "memory"], str(root))
    registered = True if code == 0 or _in_mcp_file(root) else None if code is None or code < 0 else False
    try:
        client.call("GET", "/health", start=False)
        service = True
    except (ServiceDown, EngineError):
        service = False

    return connect.Findings(
        root=str(root), git=git, mem=str(client.settings.home.resolve() / "bin" / "mem"), name=name,
        settings=settings.relative_to(root).as_posix() if settings else None, settings_error=error,
        folders=tuple(sorted(folders.items())),
        # Rules files are what the agent reads anyway, not documents to search.
        files=tuple(p for p in markdown if "/" not in p and p not in RULES_FILES),
        graph=(root / connect.GRAPH_EXPORT).is_file(),
        rules_files=rules_files, rules_mention=rules_mention,
        memory_folder=_memory_folder(root, git, settings),
        exclude_file=exclude or ".git/info/exclude",
        claude=code is not None, registered=registered, service=service,
    )  # fmt: skip


def check(f: connect.Findings, client: Client) -> list[connect.Item]:
    root = Path(f.root)
    loads = f.settings is not None and not f.settings_error
    if loads:
        settings = connect.Item("settings", "ok", f"{f.settings} (project {f.name})", required=True)
    else:
        why = f.settings_error or f"no {project_config.FILE_NAME} in the root or in {project_config.FOLDER}/"
        settings = connect.Item("settings", "missing", why, required=True)

    if not f.git:
        index = connect.Item("index", "missing", "not a git checkout — the engine indexes only git checkouts",
                             required=True)  # fmt: skip
    elif not loads:
        index = connect.Item("index", "not checked", "the settings do not load", required=True)
    else:
        try:
            checkout = client.call("POST", "/status", {"checkout": f.root}, start=False)["checkout"]
        except ServiceDown as exc:
            index = connect.Item("index", "not checked", f"the service does not answer ({exc}); start it with "
                                 f"{Path(f.mem).parent / 'up'}", required=True)  # fmt: skip
        else:
            if checkout.get("registered") is False:
                index = connect.Item("index", "missing", "not indexed yet — the first search indexes it",
                                     required=True)  # fmt: skip
            elif not checkout["files"]:
                index = connect.Item("index", "missing", "0 documents — check `roots` in the settings",
                                     required=True)  # fmt: skip
            else:
                index = connect.Item("index", "ok", f"{checkout['files']} documents, {checkout['sections']} sections",
                                     required=True)  # fmt: skip

    if f.registered is None:
        why = "`claude` gave no answer" if f.claude else f"no `claude` on PATH and no `memory` in {MCP_FILE}"
        tools = connect.Item("tools", "not checked", why)
    elif f.registered:
        tools = connect.Item("tools", "ok", "server `memory` is registered for this project")
    else:
        tools = connect.Item("tools", "missing", "server `memory` is not registered for this project")

    if f.rules_mention:
        rules = connect.Item("rules", "ok", f"{', '.join(f.rules_mention)} mentions `{connect.TOOL}`")
    else:
        rules = connect.Item("rules", "missing", f"no rules file in the root mentions `{connect.TOOL}`")

    if not f.git:
        hidden = connect.Item("git", "not checked", "not a git checkout")
    elif not (root / project_config.FOLDER).exists():
        hidden = connect.Item("git", "not checked", f"no {project_config.FOLDER}/ folder")
    elif _git(root, "status", "--porcelain", "--", project_config.FOLDER).stdout.strip():
        hidden = connect.Item("git", "missing", f"{project_config.FOLDER}/ shows in `git status`")
    else:
        hidden = connect.Item("git", "ok", f"{project_config.FOLDER}/ does not show in `git status`")
    return [settings, index, tools, rules, hidden]


def cmd_connect(args: argparse.Namespace, client: Client) -> int:
    found = scan(args.path, client)
    if args.check:
        items = check(found, client)
        ok = connect.passed(items)
        if args.json:
            print(json.dumps({"ok": ok, "items": [asdict(i) for i in items]}, ensure_ascii=False, indent=2))
        else:
            print(connect.check_text(items))
        return 0 if ok else 1
    text = connect.brief(found)
    if args.json:
        print(json.dumps({**asdict(found), "missing": list(connect.missing(found)), "brief": text,
                          "tokens": estimate_tokens(text)}, ensure_ascii=False, indent=2))  # fmt: skip
    else:
        print(text)
    return 0
