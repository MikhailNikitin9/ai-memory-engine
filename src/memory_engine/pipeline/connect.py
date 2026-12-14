"""`mem connect`: what was found in a project, as a brief for the agent that works there. No I/O.

The command changes nothing; the agent makes the changes, fitted to the project, with its person's yes.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass

SETTINGS_PATH = ".memory/memory.toml"
GRAPH_EXPORT = "graphify-out/graph.json"
TOOL = "memory_search"  # a rules file that names it already tells the agent to ask the engine
ASK = "Ask your person before changing this."  # said with every step
# The block carries a mark with this number, so that a project can be told its rules are from an earlier
# engine. Raise it whenever a rule changes what an agent should do. A block without a mark is version 1.
RULES_VERSION = 2
RULES_MARK = "memory-engine-rules-"
AGENTS_FOLDER = ".claude/agents"  # sub-agents read their own instruction files, not the project's rules file
# What an agent with older rules does differently: the reasons to update, said with the update step.
RULES_CHANGES = (
    "an exact name goes to grep, not to the engine",
    "`fast` for simple questions when several agents ask at once",
    "the shell command when the tool is not loaded",
)

# The one copy of the rules block; the README shows the same text with a placeholder path.
RULES = """\
## Project memory

This project is indexed by a local memory engine (MCP server `memory`). Keep this mark: `{mark}`.

- For a question in words (where is it described, why was it decided), before reading or grepping files
  call `memory_search` with `checkout` = the absolute path of this checkout and `query` = the question.
- For an exact name (function, setting, file) just grep: the engine only adds a step.
- Read a file only when the answer points to it (`path:lines`) or says `nothing found`.
- `matched by meaning` — check the passage before relying on it. `weak match` — treat as a guess.
- Several agents asking at once? Answers queue, a few seconds each: give simple questions `preset` = `fast`.
- When you learn something a later session will need, save it with `memory_remember` (one short note).
  Never put a password, token or key in a note.
- `memory_search` not loaded yet (needs a tool search first), or no MCP tools? Use the shell, one step
  less: `{mem} search "question"`.
"""


@dataclass(frozen=True)
class Findings:
    root: str
    git: bool
    mem: str  # absolute path of the engine's `mem`
    name: str  # proposed project name
    settings: str | None = None  # the settings file, relative to the root
    settings_error: str | None = None  # why it does not load
    folders: tuple[tuple[str, int], ...] = ()  # top-level folders that hold markdown, with file counts
    files: tuple[str, ...] = ()  # markdown files in the root itself
    graph: bool = False  # an export at GRAPH_EXPORT
    rules_files: tuple[str, ...] = ()
    rules_mention: tuple[str, ...] = ()  # those that name TOOL
    rules_old: tuple[str, ...] = ()  # those of them whose rules are of an earlier version
    agent_files: int = 0  # instruction files of sub-agents in AGENTS_FOLDER
    agent_mention: tuple[str, ...] = ()  # those of them that name TOOL
    agent_old: tuple[str, ...] = ()  # those of them that name it with no mark of the current version
    memory_folder: str = "no git"  # ignored | tracked | visible | not used | no git
    exclude_file: str = ".git/info/exclude"
    claude: bool = False  # the executable is on PATH
    registered: bool | None = None  # None: could not be checked
    service: bool = False


@dataclass(frozen=True)
class Item:
    name: str
    state: str  # ok | missing | outdated | not checked
    text: str
    required: bool = False


def rules_text(mem: str) -> str:
    return RULES.replace("{mem}", mem).replace("{mark}", f"{RULES_MARK}{RULES_VERSION}")


def rules_version(text: str) -> int:
    """The version of the rules a file holds: the highest mark in it; 1 when it names the tool without a mark."""
    found = [int(n) for n in re.findall(re.escape(RULES_MARK) + r"(\d{1,6})", text)]
    return max(found, default=1)


def mcp_json(mem: str) -> str:
    return json.dumps({"mcpServers": {"memory": {"command": mem, "args": ["mcp"]}}})


def roots(folders: Sequence[tuple[str, int]], files: Sequence[str]) -> tuple[str, ...]:
    return (*(name for name, _ in folders), *files) or (".",)


def settings_text(name: str, document_roots: Sequence[str], graph: bool) -> str:
    """A `memory.toml` that loads as it is; what cannot be known from a scan is left as commented examples."""
    listed = ", ".join(json.dumps(r, ensure_ascii=False) for r in document_roots)
    mark = "" if graph else "# "
    return (
        "[project]\n"
        f"name = {json.dumps(name, ensure_ascii=False)}\n"
        "\n"
        "[documents]\n"
        f"roots = [{listed}]\n"
        '# exclude = ["docs/drafts/**"]   # not indexed\n'
        '# history = ["docs/archive/**"]  # only when history is asked for\n'
        '# never = ["credentials/**"]     # never read\n'
        "\n"
        f"{mark}[graph]{'' if graph else '  # code graph export'}\n"
        f'{mark}path = "{GRAPH_EXPORT}"\n'
    )


DOWN = "does not answer — start it with the `up` next to `mem`; if that fails, follow the engine's QUICK_INSTALL.md"


def plain(text: str) -> bool:
    """A name that is safe to print into the brief: a file name from the project could otherwise forge a
    heading or a step of it (a line break) or close a code span (a backquote)."""
    return text.isprintable() and "`" not in text


def _shown(text: str, quotes: bool = False) -> str:
    """`text` with what `plain` refuses replaced; `quotes` keeps backquotes (a line of ours that has them)."""
    return "".join(c if c.isprintable() and (quotes or c != "`") else "?" for c in text)


def outdated(f: Findings) -> tuple[str, ...]:
    """Files that name the tool under rules of an earlier version: rules files, then sub-agent files."""
    return (*f.rules_old, *(f"{AGENTS_FOLDER}/{name}" for name in f.agent_old))


def missing(f: Findings) -> tuple[str, ...]:
    """The steps still to do, in the order the brief gives them."""
    steps = []
    if not f.git:
        steps.append("git")
    if f.settings is None or f.settings_error:
        steps.append("settings")
    if f.memory_folder == "visible":
        steps.append("hide")
    if not f.registered:
        steps.append("tools")
    if not f.rules_mention:
        steps.append("rules")
    elif outdated(f):
        steps.append("update")
    return tuple(steps)


def _found(f: Findings) -> list[str]:
    if f.settings is None:
        settings = "none"
    else:
        settings = f"`{f.settings}`" + (f" — does not load: {_shown(f.settings_error)}" if f.settings_error else "")
    markdown = ", ".join([*(f"`{name}/` ({n})" for name, n in f.folders), *(f"`{name}`" for name in f.files)])
    if not f.rules_files:
        rules = "none"
    else:
        rules = ", ".join(f"`{r}`" for r in f.rules_files) + "; " + (
            "`" + "`, `".join(f.rules_mention) + f"` mentions `{TOOL}`" if f.rules_mention
            else f"none mentions `{TOOL}`"
        )  # fmt: skip
    if f.registered is None:
        tools = "registration of the server `memory` could not be checked"
    else:
        tools = f"server `memory` {'registered' if f.registered else 'not registered'} for this project"
    folder = {"ignored": "ignored by git", "tracked": "tracked by git (shared with the team)",
              "visible": "not ignored by git", "not used": "not used (the settings are in the root)",
              "no git": "not a git checkout"}[f.memory_folder]  # fmt: skip
    return [
        f"- root: `{_shown(f.root)}` ({'git checkout' if f.git else 'not a git checkout'})",
        f"- settings: {settings}",
        f"- markdown: {markdown or 'none found'}",
        f"- code graph export `{GRAPH_EXPORT}`: {'there' if f.graph else 'none'}",
        f"- agent rules files: {rules}",
        *_agents_found(f),
        f"- `.memory/`: {folder}",
        f"- Claude Code: {'on PATH' if f.claude else 'no `claude` on PATH'}; {tools}",
        f"- engine service: {'answers' if f.service else DOWN}",
        f"- engine: `{f.mem}` (`mem` below)",
    ]


def _agents_found(f: Findings) -> list[str]:
    if not f.agent_files:
        return []
    names = f"`{TOOL}` in {len(f.agent_mention)}" if f.agent_mention else f"none mentions `{TOOL}`"
    files = "1 file" if f.agent_files == 1 else f"{f.agent_files} files"
    return [f"- sub-agent instructions: `{AGENTS_FOLDER}/` ({files}; {names})"]


def _agents_too(f: Findings) -> str:
    """Sub-agents do not read the project's rules file: without a line of their own they never ask the engine."""
    if not f.agent_files:
        return ""
    return (f" Sub-agents read their own files in `{AGENTS_FOLDER}/`, not this one: give each that searches the "
            f"project a line that points at the block and carries its mark (`{RULES_MARK}{RULES_VERSION}`).")


def _steps(f: Findings) -> list[str]:
    mem = shlex.quote(f.mem)
    out: list[str] = []
    for key in missing(f):
        n = len(out) + 1
        if key == "git":
            out.append(f"{n}. **Git.** The engine indexes only a git checkout with at least one commit, and this "
                       "folder is not one. Ask your person whether to run `git init` and make a first commit; "
                       "without that, stop here.")  # fmt: skip
        elif key == "settings" and f.settings is not None:
            out.append(f"{n}. **Settings.** Fix `{f.settings}` so that it loads (see above). {ASK}")
        elif key == "settings":
            text = settings_text(f.name, roots(f.folders, f.files), f.graph)
            out.append(f"{n}. **Settings.** Create `{SETTINGS_PATH}`; fit name, roots and patterns to the project "
                       "(paths are relative to its root; a decision log and control questions can be added "
                       f"later — the engine's README, \"Connect a project\"). {ASK}\n```toml\n{text}```")  # fmt: skip
        elif key == "hide":
            where = _shown(f.exclude_file)
            out.append(f"{n}. **Hide the folder from git.** Append the line `.memory/` to `{where}`, not "
                       f"to `.gitignore` — unless the person wants it shared: then commit it. {ASK}")  # fmt: skip
        elif key == "tools":
            how = (f"In the project root run `claude mcp add memory -- {mem} mcp`." if f.claude else
                   f"No `claude` program was found: merge into the MCP file of the client in use, keeping its other "
                   f"servers, `{mcp_json(f.mem)}`.")
            out.append(f"{n}. **Register the tools.** {how} The tools appear in sessions started after this: "
                       f"tell the person to open a new one. {ASK}")  # fmt: skip
        elif key == "update":
            old = ", ".join(f"`{_shown(r)}`" for r in outdated(f))
            out.append(f"{n}. **Update the rules.** These name `{TOOL}` under rules of an earlier engine: {old}. "
                       "Where a file holds the engine's block, bring that block up to the one below, in the "
                       "file's structure and language. Where it only mentions the tool in the person's own "
                       "words, leave those words and append the block (in a sub-agent file: one line that "
                       "points at the block and carries the mark). Keep the mark; never replace or reorder "
                       f"anything else. New since then: {'; '.join(RULES_CHANGES)}.{_agents_too(f)} "
                       f"{ASK}\n```markdown\n{rules_text(mem)}```")  # fmt: skip
        else:
            hide = f" (add it to `{_shown(f.exclude_file)}` too)" if f.git else ""
            out.append(f"{n}. **Rules.** Add this block to the file the project's agent reads at the start of a "
                       "session, in that file's structure and language. Append; never replace or reorder what "
                       "is there. Which file: for Claude Code the person's own `CLAUDE.local.md`"
                       f"{hide} — or `CLAUDE.md` when they want the rule shared with the team; for another agent "
                       f"its own rules file (`AGENTS.md`, a file under `.cursor/rules/`).{_agents_too(f)} "
                       f"{ASK}\n```markdown\n{rules_text(mem)}```")  # fmt: skip
    return out


def brief(f: Findings) -> str:
    steps = _steps(f)
    return "\n".join([
        "# Connect this project to the memory engine — a brief for its AI agent",
        "",
        "`mem connect` only looked and changed nothing. **Your task: connect this project now.** Do the steps "
        "under \"To do\" in order, fitted to the project, asking your person before each change; then run the "
        "checks and report what you changed.",
        "",
        "## Found",
        *_found(f),
        "",
        "## To do",
        *(steps or ["Nothing is missing: settings, tools and rules are in place and up to date."]),
        "",
        "## Check",
f'- Ask one real question in words, not an exact name, with `{TOOL}` or `mem search "question"`; the first '
        "one indexes the project.",
        "- `mem connect --check`: settings and index must say `ok`.",
        "- Undo, with your person's yes: remove the rules block, `claude mcp remove memory`, delete the "
        "settings you created.",
    ])  # fmt: skip


def check_text(items: Sequence[Item]) -> str:
    width = max(len(i.name) for i in items)
    return "\n".join(
        f"{i.name:<{width}}  {i.state}{'' if i.required or i.state != 'missing' else ' (optional)'}"
        f"{' — ' if i.state != 'not checked' else ': '}{_shown(i.text, quotes=True)}"
        for i in items
    )


def passed(items: Sequence[Item]) -> bool:
    return all(i.state == "ok" for i in items if i.required)
