# Quick install — for an AI agent

You are an AI agent asked to install the memory engine and connect a project to it. Follow the steps in
order. Each step has a check; do not go on until the check passes. Full reference: [`README.md`](README.md);
worked examples with real output: [`docs/EXAMPLES.md`](docs/EXAMPLES.md).

Two folders are involved — keep them apart:

- `ENGINE` — the folder of this repository (where this file is).
- `PROJECT` — the root of the project to connect. It must be a git checkout.

## Rules

- **Ask the user before:** step 2 (`bin/mem setup` downloads about 1.7 GB and the install takes about 2.1 GB of disk — the only network use), and
  step 6 (it changes the user's agent settings).
- **Write nothing into `PROJECT` except the folder `.memory/`.** Do not edit its `.gitignore`, `CLAUDE.md`
  or any other file unless the user asks.
- **Never print, copy or commit** the files `token` and `db_password` in `~/.config/memory-engine/`.
- **Do not start, stop or remove other Docker containers.** The engine owns only the container
  `memory-engine`.
- If a check fails and the fix is not listed in [If something fails](#if-something-fails), stop and tell
  the user what you saw.

## 1. Check what is needed

```bash
uname -sm                          # expected: Darwin arm64 (other platforms are untested)
docker info >/dev/null && echo docker-ok     # Docker must be running
uv --version                       # https://docs.astral.sh/uv/
python3 --version                  # 3.12 or newer; if older, do not stop here — `uv` usually installs
                                   # the right Python itself in step 2 (not verified on a clean machine)
git --version
curl --version | head -1 && openssl version && docker compose version     # all three are used by bin/up
df -h ~ | tail -1                  # about 2.1 GB free is needed
```

Check: every line answers, `docker-ok` is printed. Missing Docker or `uv` — ask the user to install it.

## 2. Install (once per machine, network — ask first)

```bash
cd ENGINE
bin/mem setup
bin/mem setup --check
```

Check: `bin/mem setup --check` exits with 0. Already installed? `--check` alone passing means this step can
be skipped.

## 3. Start

```bash
cd ENGINE
bin/up
bin/mem status
```

Check: `bin/up` prints `database  127.0.0.1:5460` and `service   127.0.0.1:8460`; `bin/mem status` shows
`service   up` and `database  up`. `bin/up` is safe to repeat.

## 4. Connect the project

**Shortcut for steps 4, 6 and 7:** run `ENGINE/bin/mem connect PROJECT`. It changes nothing and prints what
it found in the project and the steps still missing, with the exact text for each. Do those steps, asking
the user before each change, then run `ENGINE/bin/mem connect --check PROJECT` after the first question
(step 5). The sections below explain each step in full.

**After the engine was updated:** run `ENGINE/bin/mem connect --check PROJECT`. If the line `rules` says
`outdated`, run `ENGINE/bin/mem connect PROJECT` and do its step "Update the rules": bring the block in the
named files up to the new text, keep the mark `memory-engine-rules-N`, change nothing else, ask the user
first. Sub-agents read their own files (`.claude/agents/`): they need the rule too.

Look at `PROJECT` first: where its markdown documents are (`docs/`, `README.md`, …), whether it has old or
archived material, a decision log, or a code-graph export (a node-link JSON, for example
`graphify-out/graph.json`). Then write `PROJECT/.memory/memory.toml`:

```toml
[project]
name = "my-project"             # unique, lowercase, no spaces

[documents]
roots = ["docs", "README.md"]   # folders and files with markdown, relative to the project root
```

Add only the optional parts the project really has:

```toml
[documents]
exclude = ["docs/drafts/**"]                 # not indexed
history = ["docs/archive/**", "**/LOG.md"]   # indexed, shown only when history is asked for
never   = [".env*", "credentials/**"]        # never read

[graph]
path = "graphify-out/graph.json"             # only if this file exists; the engine does not build it

[decisions]
index  = "docs/DECISIONS.md"                 # lines like: - 2026-01-15 · active · [Title](decisions/2026-01.md)
bodies = "docs/decisions/*.md"               # bodies under headings: ## 2026-01-15 — Title
```

Keep the folder out of the project's history without touching `.gitignore` (skip this if the user wants to
commit the settings for the team):

```bash
cd PROJECT && echo ".memory/" >> .git/info/exclude
```

Check: `cd PROJECT && git status --short` does not list `.memory/`.

## 5. Ask the first question

```bash
ENGINE/bin/mem search "a question the project's documents answer" --checkout PROJECT
```

Check: the first line is `# project <name> · HEAD <sha> · N matches`, the second says
`# index: N of N files re-indexed just now`, and numbered fragments with `path:lines` follow.

- A large project (thousands of sections) answers at once from word search and says that meaning search is
  still catching up; this takes up to about half an hour, once, in the background.
  `ENGINE/bin/mem status --checkout PROJECT` shows `vectors N of M`.
- `# nothing found` for a question the documents do answer means `roots` point at the wrong place.

## 6. Give the agent the tools (changes the user's agent settings — ask first)

For Claude Code, run inside `PROJECT`. The registration is stored in the user's own settings for this
project, not in the repository:

```bash
cd PROJECT && claude mcp add memory -- ENGINE/bin/mem mcp
claude mcp list
```

Use the absolute path of `ENGINE`. Another MCP client: register a stdio server with the command
`ENGINE/bin/mem` and the argument `mcp`. No token goes into any client file — the program reads it itself.

Check: `claude mcp list` shows `memory`. Tools appear in sessions started after this: `memory_search`,
`memory_status`, `memory_remember`, `memory_stats`.

## 7. Make agents ask the engine first (changes a rules file — ask first)

Registered tools are not enough: an agent with `grep` at hand often keeps using it. Ask the user which file
to put the rule in, then add the block from the README section
[Make agents use it](README.md#make-agents-use-it) with the real engine path:

- Claude Code: `PROJECT/CLAUDE.md`, or — to leave the project untouched — `PROJECT/CLAUDE.local.md` or
  `~/.claude/CLAUDE.md`.
- Agents that read `AGENTS.md`: `PROJECT/AGENTS.md`. Cursor: a rule file under `PROJECT/.cursor/rules/`.

This is the one exception to "write nothing into `PROJECT` except `.memory/`", and only with the user's yes.
Check: in a new session a question about the documents leads to a `memory_search` call, and
`ENGINE/bin/mem stats --today --checkout PROJECT` counts it.

## 8. Tell the user

Report: what was installed and where; which rules file you changed, if any; the project name and roots you chose; which optional parts are on
(history, graph, decisions) and which are not and why; the answer to the first question; and how to
disconnect.

## How to use it afterwards

- For a question in words — where something is described, why it was decided, what the rules are — call
  `memory_search` with `checkout` = the absolute path of the project root and `query` = the question,
  before reading files. Read a file only when the answer points to it.
- For an exact name you already know (a function, a setting, a file) search the usual way: one grep finds
  it, the engine would only add a step.
- Two passages come quoted, the rest as `path:lines` to read when needed.
- In a client that loads tools on demand (`memory_search` has to be searched for first), call the shell
  instead: `mem search "question" --checkout PATH`. It saves one step per question.
- Answers come one at a time, a few seconds each. When several agents ask at once, give simple questions
  `preset` = `fast` (no second model: almost instant, a little less exact).
- Marks in an answer: `nothing found` — most likely not in the project; `weak match` — guesses;
  `matched by meaning` — check the passage; a graph warning — code links may be outdated.
- Faster and cheaper variants: `"rerank": false`, `"preset": "fast"`. Narrower: `"in": "docs/api/"`.
- `memory_remember` keeps a short note for later sessions. Never put a password, token or key in it.
- When the user asks how much the engine was used, call `memory_stats`. It reports counts, not a saving —
  do not turn its numbers into a claim about money or tokens saved.

## Disconnect

```bash
cd PROJECT && rm -rf .memory && claude mcp remove memory
```

Stop the engine: `ENGINE/bin/down` (data stays). Remove it completely: see the FAQ in
[`README.md`](README.md#faq).

## If something fails

| What you see | What to do |
|---|---|
| `mem setup: uv is required` | ask the user to install `uv` |
| `mem: not installed; run …/bin/mem setup` · `bin/up: not installed` | do step 2 |
| `bin/up: the database container did not start` | Docker is not running, or the image is missing (step 2); details in `~/.config/memory-engine/compose.log` |
| `no memory.toml at or above …` | wrong `--checkout`, or the file is not at `PROJECT/.memory/memory.toml` |
| `[project] name is required` · `must stay inside the project` | fix `memory.toml`: a name is needed; roots are relative and inside the project |
| `# not available: semantic …` or `reranker …` in an answer | the models are not installed or did not start; run `bin/mem setup --check`; answers still come from word search |
| `# not available: graph (no [graph] in memory.toml)` | normal when no code graph is configured |
| the first answer after a pause takes much longer | normal: the models were stopped after 15 idle minutes and load again |
| port 8460 or 5460 is taken | tell the user; see "A port is taken" in the README FAQ |
| the agent does not see the tools | start a new session; check `claude mcp list`; the path to `bin/mem` must be absolute |
