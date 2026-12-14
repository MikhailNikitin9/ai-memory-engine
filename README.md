# AI Memory Engine

**English** · [Русский](README_RU.md)

**Persistent Project Intelligence for AI Coding Agents.**
Local-first knowledge, code context and persistent memory across every agent and every session.

A local memory and search service for AI coding agents. Instead of reading whole files to find one fact, an
agent asks a question and gets back the few passages that matter — from the project's documents, code graph
and decision log — each with its file, lines and heading.

It indexes markdown documents. Code is searched only through a code-graph file — a JSON list of functions
and who calls whom, built by a separate tool such as graphify. The engine reads that file; it does not
build it.

**Measured against plain file search (grep) in real agent sessions:** a search session costs **24–26 % less**,
with **half the calls to the model** and **15 % less text** in the agent's context; 12 of 12 answers
correct against 11 of 12. The session takes about a third longer (75 s against 56 s). One project, 12
questions, three runs each; answers were marked by the person who ran the trial, not blind — details in
[Results](#results).

- **Local.** One service and one database on this machine, for any number of projects. Nothing leaves the
  machine; the network is used only by `bin/mem setup`.
- **Three ways in:** MCP (for agents), REST, and the command line `bin/mem`.
- **A project joins with one settings file**, kept in a folder of its own. The engine holds no project name,
  path or wording, and writes nothing into the project.
- **Honest answers.** The index is brought up to date before every answer; when a part was not available,
  a quote was cut, the code graph is older than the checkout, or nothing was found, the answer says so.

## Quick start

Once per machine — install and start (about 2 GB, the only step that uses the network):

```bash
git clone https://github.com/MikhailNikitin9/ai-memory-engine.git && cd ai-memory-engine
bin/mem setup && bin/up
```

Then, in the project you want to connect, ask your AI agent to run this and do what it prints:

```bash
/path/to/ai-memory-engine/bin/mem connect
```

`mem connect` changes nothing itself. It looks at the project and prints a task for the agent: what it
found, the settings to create, how to register the tools, and the rule to add to the file the agent reads
— each step with "ask your person first". When the agent is done, `mem connect --check` confirms it.
Details: [Connect a project](#connect-a-project).

## What an answer looks like

A question to the small test project in `tests/fixtures/` — two passages quoted, the rest as addresses to
read when needed:

```text
$ bin/mem search "How long can a reader keep a borrowed book?"
# project library · HEAD 9e9e842 · 21 matches
1. docs/lending.md:1-8 · Lending rules > Loan period [fulltext+semantic]
   A reader can keep a borrowed book for 21 days. The period starts on the day the book leaves the desk,
   not on the day it was reserved. The limit is set by `LENDING_MAX_DAYS` and applies to every branch …
2. docs/lending.md:10-13 · Lending rules > Renewals [fulltext+semantic]
   A loan can be renewed twice, each time for 14 more days, unless another reader has reserved the same …
3. docs/decisions/2026-01.md:9-13 · 2026-01-12 — Loans are renewed by e-mail request (LIB-7) · decision 2026-01-12, superseded
4. docs/lending.md:15-19 · Late returns
5. docs/lending.md:21-24 · Reservations
# more: read path:lines for the full text · narrow with in=docs/ · all quotes with detail=full
```

And when the project does not hold the answer:

```text
$ bin/mem search "how do I export customers to a spreadsheet"
# nothing found: neither the question's words nor the second model match any section — most likely not in the project's documents. Nearest, not an answer:
- docs/guides/import.md:8-12 · Running the import
```

> **AI agent asked to install or connect this engine?** Read [`QUICK_INSTALL.md`](QUICK_INSTALL.md) — the
> steps in order, each with a check.

Contents: [Quick start](#quick-start) · [Goal](#goal) · [Results](#results) · [Requirements](#requirements) ·
[Install](#install) · [Architecture](#architecture) · [Connect a project](#connect-a-project) ·
[MCP](#mcp) · [Make agents use it](#make-agents-use-it) ·
[Turning parts on and off](#turning-parts-on-and-off) ·
[Usage statistics](#usage-statistics) · [Updating](#updating) ·
[Commands](#commands) · [FAQ](#faq) · [Known limits](#known-limits) · [Development](#development) ·
[License](#license)

Worked examples for every part, with real output: [`docs/EXAMPLES.md`](docs/EXAMPLES.md).

## Goal

1. **Make an agent's search for context cheaper.** A question costs one short answer with addresses instead
   of a chain of greps and file reads, each of which makes the model re-read its whole context.
2. **Give a new session correct, current context fast** — the right section, the valid decision, the place
   in the code — and never a silently stale answer.
3. **Be one product for many projects.** A project connects in minutes and disconnects by deleting one
   folder; nothing leaves the machine.

**When it is not the right tool:**

- The project's documents are few and short — an agent reads them directly at the same cost.
- The knowledge is not in markdown — other formats are not indexed.
- The machine cannot spare about 2 GB of memory, or 2–3 seconds per answer is too slow.
- You are not on macOS with Apple Silicon — nothing else has been tried.

## Results

Measured on one real project (317 markdown files, 143 of them marked as history; a code graph of 42 000
nodes). Method, every number and the charts: [`docs/RESULTS.md`](docs/RESULTS.md).

**Against plain file search (grep) in real agent sessions** — Claude Code (desktop app) with the model
`claude-fable-5-2`, the same 12 questions, the same duty to check each answer against its source, three
runs each. Whether an answer was correct was judged by the person who ran the trial, not blind:

| | With the engine | In numbers |
|---|---|---|
| Cost of the session | **24–26 % less** | 147 257 against 199 332 cost units: −26 % as logged, −24 % when the first call is counted the same way for both. Cost units = input + cache write × 1.25 + cache read × 0.1 + output × 5 |
| Calls to the model | **50 % fewer** | 5 against 10 — this is where the saving comes from |
| Text added to the agent's context | **15 % less** | 22 276 against 26 182 tokens |
| Correct answers | 12 of 12 against 11 of 12 | in every run; the miss without the engine was a question in one language about a document in another |
| Spread of cost between runs | **1–7 %** against 65 % | the cheapest grep run cost as much as the engine, the dearest 1.7 times more |
| Time of the session | about a third slower | 75 s against 56 s, measured before the answer was shortened; not re-measured since |

**Quality of the answers** — 61 control questions: 49 have an answer in the project and 12 deliberately
have none. Plus two sets written in advance and run blind: one of 26 questions, and a later one of 24
(13 with an answer):

| | Result | In per cent |
|---|---|---|
| The needed passage is among the first five | 40 of 49 questions | 82 % |
| The needed passage comes first | 31 of 49 | 63 % |
| Blind questions passed, run once per stage | 19 of 26, all 19 with the right result first | 73 % |
| Code names: definition found / found with a typo / caller listed | 3 of 3 / 2 of 2 / 3 of 3 | few questions — a direction, not a rate |
| Correct answers wrongly marked "nothing found" or "weak match" | 0 of 40, and 0 of 13 on a new blind set | 0 % |
| Questions with no answer in the project that are marked so | 9 of 12 | 75 % — the other 3 are the main open defect |

**Size and speed of one answer:**

| | Result |
|---|---|
| A typical answer | about 700 tokens; at most 1 500 |
| A "nothing found" answer | about 300 tokens |
| Response time | 2.3 s on a quiet machine, 3.3 s and more on a busy one; 0.25 s without the second model; 0.13 s with word search only |

What these numbers do not say: they are "find and answer" questions on one project. In ordinary work
searching is only part of the cost, so the saving there is smaller and has not been measured. See
[Known limits](#known-limits).

## Requirements

**Software:**

- macOS on Apple Silicon — the only platform it has been run on. The installer also knows Intel macOS and
  Linux x64 / arm64, untested.
- Docker, running — for the PostgreSQL container. Without it neither `bin/mem setup` nor `bin/up` works.
- [`uv`](https://docs.astral.sh/uv/), Python ≥ 3.12, `git`, `curl`, `openssl`, and Docker Compose v2
  (`docker compose`) — the last three are used by `bin/up`.
- A project to connect must be a git checkout — here and below, a *checkout* is the project's folder on
  disk, a working copy of its git repository.

**Disk — about 2.1 GB, measured:**

| What | Size | Where |
|---|---|---|
| Two model files: [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) and [Qwen3-Reranker-0.6B](https://huggingface.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF), both Q8_0 GGUF | 1.2 GB | `~/.config/memory-engine/models/` |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | 42 MB | `~/.config/memory-engine/llama.cpp/` |
| Python environment | 122 MB | `.venv/` in the engine's folder |
| PostgreSQL image with [pgvector](https://github.com/pgvector/pgvector) | 463 MB | Docker |
| Database | about 150–260 MB with one project of 317 documents | Docker volume `memory-engine_pgdata` |

**Memory:** about 0.15 GB while idle; about 2.2 GB while both models are loaded. The models stop by
themselves after 15 idle minutes. Measured on a machine with 16 GB.

**Network:** only `bin/mem setup` uses it, once. **Ports:** 127.0.0.1:8460 (service) and 127.0.0.1:5460
(database), local only.

## Install

The short path, written for an AI agent to follow step by step: [`QUICK_INSTALL.md`](QUICK_INSTALL.md).

Once per machine:

```bash
git clone https://github.com/MikhailNikitin9/ai-memory-engine.git && cd ai-memory-engine
bin/mem setup          # environment, database image, llama.cpp, two models. The only command that uses
                       # the network; pinned revisions, verified hashes.
bin/mem setup --check  # downloads nothing: checks the hashes and that both models reproduce their cards
bin/up                 # database on 127.0.0.1:5460, service on 127.0.0.1:8460; safe to repeat
bin/mem status         # what is running and what is indexed
```

If a step fails, see the table [If something fails](QUICK_INSTALL.md#if-something-fails).

`bin/down` stops both; data and credentials stay. Credentials (database password, service token) are
generated by `bin/up` into `~/.config/memory-engine/` with mode 600 and are never in a repository.

## Architecture

<p align="center"><img src="docs/architecture.svg" alt="Architecture: MCP, REST and the command line talk to a local service; four searches — meaning, full text, code names, code graph — are merged by rank, re-read by a second model, graded and built into a short answer; PostgreSQL and two local models underneath" width="760"></p>

**What happens to a question:**

1. **Index.** The engine compares the checkout with what it has stored, by content hash, and indexes only
   what changed. Markdown is cut into sections by headings. The code graph and the decision log are imported
   when the project's settings name them.
2. **Four searches run side by side** (`mem status` calls them *legs*), each returning up to 20 candidates: full text; exact and fuzzy identifiers (finds a
   code name with a typo); meaning (Qwen3-Embedding-0.6B, finds a passage that uses other words or another
   language); the code graph (definitions, callers, callees).
3. **Fusion.** The four lists are merged by rank (reciprocal rank fusion).
4. **Second model.** Qwen3-Reranker-0.6B re-reads the first ten candidates against the question and
   reorders them.
5. **Grade.** From two signals — do the question's words occur, and how does the second model rate the best
   candidate — the answer is marked *nothing found*, *weak match*, *matched by meaning — check*, or left
   unmarked when sure.
6. **Answer.** The two best passages are quoted, the next five are given as addresses (file, lines,
   heading), code links come with the lines of the calls, and matching session notes follow. Never more
   than the token budget.

**What it is made of:**

| Part | What it is |
|---|---|
| Storage | PostgreSQL 17 with pgvector and pg_trgm, one container, the engine's own database only |
| Models | two `llama-server` processes on 127.0.0.1, started on demand, stopped after 15 idle minutes |
| Service | FastAPI on 127.0.0.1, token required, requests carrying an `Origin` header refused |
| Clients | MCP at `/mcp` and through the stdio shim `bin/mem mcp`; REST; the command line |

The code layout and the dependency rule between its layers are in [`AGENTS.md`](AGENTS.md).

## Connect a project

Everything of the engine sits in **one folder, `.memory/`, in the project root**; deleting it disconnects
the project. The only other change is optional: a short rule in the file your agent reads
([Make agents use it](#make-agents-use-it)).

**The short way — let the project's agent do it.** In the project folder:

```bash
/path/to/ai-memory-engine/bin/mem connect           # prints the task; changes nothing
/path/to/ai-memory-engine/bin/mem connect --check   # afterwards: is everything in place?
```

`mem connect` writes nothing into the project or into a client's settings. It prints what it found (documents, existing settings, rules files, whether the
tools are registered, whether the service answers) and the steps still missing, as a direct task for an AI
agent: create the settings, hide `.memory/` from git, register the tools, append the rule to the right
file. The agent makes the changes, fitted to the project, and asks you before each one; existing files are
appended to, never replaced. `--check` prints one line per part and exits 1 while the settings or the
index are missing — the index appears with the first question. It also says when the project's rules are
those of an earlier engine ([Updating](#updating)), and the task names the instruction files of
sub-agents (`.claude/agents/`), which do not read the project's rules file.

Rules files it looks for: `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.cursor/rules/`.

**By hand** — the same steps yourself:

**1. Create `.memory/memory.toml`** — the smallest one that works:

```toml
[project]
name = "my-project"             # unique key in the engine's database

[documents]
roots = ["docs", "README.md"]   # where to look, relative to the project root
```

Paths in the file are relative to the project root, not to `.memory/`. Indexed are markdown files (`.md`,
`.markdown`, up to 2 MB) under the roots that git tracks or that are untracked and not ignored.

**2. Keep the folder out of the project's history** (optional) — without editing `.gitignore`:

```bash
echo ".memory/" >> .git/info/exclude
```

To share the settings with the team instead, commit the folder.

**3. Ask a question.** The first one indexes the project — seconds for a few files; about half an hour,
once and in the background, for a few thousand sections, during which answers come from word search and
say so:

```bash
/path/to/ai-memory-engine/bin/mem search "how does login work" --checkout /path/to/my-project
```

**4. Give the agent the tools** — see [MCP](#mcp). The registration is kept by the client, outside the
project.

**Optional parts of `memory.toml`:**

```toml
[documents]
exclude = ["docs/drafts/**"]                 # not indexed
history = ["docs/archive/**", "**/LOG.md"]   # indexed, shown only when history is asked for
never   = [".env*", "credentials/**"]        # never indexed, on top of the built-in secret patterns

[graph]                                      # code graph: a node-link JSON export (e.g. from graphify).
path = "graphify-out/graph.json"             # The engine reads it, it does not build it: the project
                                             # refreshes the export; an answer warns when it is older
                                             # than the checkout.

[decisions]                                  # decision log in markdown
index  = "docs/DECISIONS.md"                 # one line per decision: 2026-01-15 · status · Title
bodies = "docs/decisions/*.md"               # bodies under headings: ## 2026-01-15 — Title

[eval]
questions = ".memory/questions.yml"          # the project's own control questions for `mem eval`
```

A `memory.toml` in the project root works too and wins over the folder.

Then register the tools ([MCP](#mcp)) and tell the agent to ask the engine first
([Make agents use it](#make-agents-use-it)) — without the second step an agent often keeps using `grep`.

**Disconnect a project:**

```bash
rm -rf .memory                 # the settings
claude mcp remove memory       # the registration, if it was made for Claude Code
```

The project's index stays in the engine's own database, not in the project; see the [FAQ](#faq) for removing
it.

## MCP

The engine gives an agent four tools: `memory_search`, `memory_status`, `memory_remember`, `memory_stats`.

**Register — Claude Code, without touching the project.** Run inside the project folder; the registration
is stored in your own Claude Code settings for this project, not in the repository:

```bash
claude mcp add memory -- /path/to/ai-memory-engine/bin/mem mcp
```

Check with `claude mcp list`, or `/mcp` inside a session. Remove with `claude mcp remove memory`.

**Register — any client that reads a JSON file** (`.mcp.json` in the project root for Claude Code):

```json
{"mcpServers": {"memory": {"command": "/path/to/ai-memory-engine/bin/mem", "args": ["mcp"]}}}
```

The path is absolute, so a committed file fits one machine only: keep it local or agree on one install path.

**How the connection works.** `bin/mem mcp` is a small program that speaks MCP over stdin and stdout and
forwards to the local service. It starts the service when it is down and reads the token itself, so no
token is written into any client file.

**Over HTTP instead** (not verified with a real client): `http://127.0.0.1:8460/mcp` with the header
`Authorization: Bearer <token>`, the token being the content of `~/.config/memory-engine/token` — keep it
out of any committed file. The service refuses a request that carries an `Origin` header; if a client sends
one, use the shim.

**The tools:**

| Tool | Argument | Meaning |
|---|---|---|
| `memory_search` | `checkout` (required) | absolute path of the project root |
| | `query` (required) | the question, in plain words or with exact code names |
| | `preset` | `fast` — word search only, no model; `default`; `deep` — the second model reads 20 candidates |
| | `rerank` | `false` skips the second model: about ten times faster, a little less exact |
| | `detail` | `short` (default) — two quotes, the rest as addresses; `full` — a quote for every fragment |
| | `in` | only paths starting with this prefix |
| | `history` | `true` includes files marked as history |
| | `budget` | token budget of the answer |
| `memory_status` | `checkout` (optional) | service, models, index, graph and notes |
| `memory_stats` | `checkout` (optional), `scope`, `period` | what the engine did: queries, tokens returned, answer time, how sure the matches were — for this session (default), the project or all projects; today, week, month or all time |
| `memory_remember` | `checkout`, `text` (required) | a short note for later sessions: at most 1 KB, checked for secrets, 30 days |
| | `task`, `files`, `pin` | the task it belongs to; the files it is about; `true` — never expires |

**What an answer looks like:** see [the example at the top](#what-an-answer-looks-like) and
[`docs/EXAMPLES.md`](docs/EXAMPLES.md).

**How an agent should use it:** see [Make agents use it](#make-agents-use-it).

**How to read the marks in an answer:**

| Line in the answer | What to do |
|---|---|
| no mark | rely on the quotes; read `path:lines` when more is needed |
| `matched by meaning, not by the question's words` | the passage is likely right; check it before relying on it |
| `weak match` | treat the fragments as guesses |
| `nothing found` | the project most likely does not hold the answer; the listed addresses are only the nearest |
| `[cut at line N; rest to line M]` | the quote is not the whole section; read the rest by its lines |
| `graph of <date> … not the current HEAD` | code links may be outdated; refresh the graph export |
| `not available: …` | a part of the search did not run; the answer is from the rest |

## Make agents use it

Connecting the project and registering the tools is not always enough: an agent that has `grep` at hand
tends to keep using it. Three things make it ask the engine first. `bin/mem connect` prints all three
as a task for the agent; below is the same by hand.

**1. Register the tools** — see [MCP](#mcp). The server sends its own short instructions when a client
connects, so with a client that passes them to the model nothing else is strictly required.

**2. Put the rule into the file your agent reads at the start of every session.** This is the step that
makes the habit reliable. Paste the block below and replace the engine path:

```markdown
## Project memory

This project is indexed by a local memory engine (MCP server `memory`). Keep this mark: `memory-engine-rules-2`.

- For a question in words (where is it described, why was it decided), before reading or grepping files
  call `memory_search` with `checkout` = the absolute path of this checkout and `query` = the question.
- For an exact name (function, setting, file) just grep: the engine only adds a step.
- Read a file only when the answer points to it (`path:lines`) or says `nothing found`.
- `matched by meaning` — check the passage before relying on it. `weak match` — treat as a guess.
- Several agents asking at once? Answers queue, a few seconds each: give simple questions `preset` = `fast`.
- When you learn something a later session will need, save it with `memory_remember` (one short note).
  Never put a password, token or key in a note.
- `memory_search` not loaded yet (needs a tool search first), or no MCP tools? Use the shell, one step
  less: `/path/to/ai-memory-engine/bin/mem search "question"`.
```

| Agent | File it reads | To keep the project untouched |
|---|---|---|
| Claude Code | `CLAUDE.md` in the project root | `CLAUDE.local.md` (your own, git-ignored) or `~/.claude/CLAUDE.md` (all your projects) |
| Codex and other agents that read `AGENTS.md` | `AGENTS.md` in the project root | the agent's user-level instructions file |
| Cursor | a rule file under `.cursor/rules/` | user rules in Cursor's settings |

Verified with Claude Code only; for the other agents the file names are theirs and the engine has not
been tried with them. The block is about 180 tokens, read once per session.

**3. Check that it works.** Start a new session and ask something the documents answer. The agent should
call `memory_search` before it opens files. Then look at the count:

```bash
bin/mem stats --today
```

If it shows no queries: the tools are not registered for this project (`claude mcp list`), the session was
started before the registration, or the rule file is not the one your agent reads.

**Saying it once.** In a single session, without any file: *"Use memory_search before reading files; the
checkout is /absolute/path/of/the/project."*

## Turning parts on and off

**For one question:**

| Part | Off | On again |
|---|---|---|
| Second model (reranker) | `--no-rerank` · MCP `"rerank": false` | default |
| Both models — meaning search and reranker | `--preset fast` · MCP `"preset": "fast"` | default |
| Short layout | `--full` · MCP `"detail": "full"` | default |
| Files marked as history | default | `--history` · MCP `"history": true` |
| Everything outside one folder | `--in docs/api/` · MCP `"in": "docs/api/"` | default |

**For a project** — in `.memory/memory.toml`:

| Part | Off | On |
|---|---|---|
| Code graph and call lines | no `[graph]` section | `[graph] path = "…"` |
| Decision log | no `[decisions]` section | `[decisions] index = "…"`, `bodies = "…"` |
| A folder or a file | list it in `exclude` (or `never` for secrets) | list it under `roots` |
| Old material in ordinary answers | list it in `history` | leave it out of `history` |
| Session notes | nothing is stored until `memory_remember` or `mem remember` is called | — |
| The whole engine for this project | remove the MCP registration; delete `.memory/` | [Connect a project](#connect-a-project) |

**For the machine:**

| Part | How |
|---|---|
| The service and the database | `bin/down` stops both, `bin/up` starts them; data stays |
| How long an idle model stays in memory | `MEMORY_ENGINE_MODEL_IDLE_SECONDS=300 bin/up` (default 900) |
| How long a note lives | `MEMORY_ENGINE_NOTE_DAYS=14 bin/up` (default 30) |

Not available yet: a per-project default for the preset or the second model (each request chooses), and a
switch that hides `memory_remember` from an agent.

## Usage statistics

The engine counts what it does, per project and per agent session, and shows it on request — in a shell
with `bin/mem stats`, or inside a session by asking the agent for the engine's statistics (it calls
`memory_stats`):

```text
# memory engine · project library · this session (since 22:42)
queries 2 · tokens returned 528 (median 264) · answer time median 50 ms
match: sure 2 · by meaning 0 · weak 0 · nothing found 0
modes: fast 2 · second model ran 0 times
# counts of what the engine did. What a session saved is not measured here: that needs a run without the engine to compare with.
```

- **Facts only.** It never states a saving: one session cannot tell what the same work would have cost
  without the engine. That is measured by comparing two runs — see [Results](#results).
- **What is stored** for each query: time, mode, number of fragments, tokens returned, answer time, how
  sure the match was, a random id of the session and the client's name. **The text of a question is not
  stored.** Runs of `bin/mem eval` are not counted.
- **Sharing is your decision.** `bin/mem stats --export report.json` writes an anonymous report — numbers,
  the engine's version and the platform; project names become `project-1`, `project-2`; no paths, no
  session ids. `bin/mem stats --share` prints the same as a few lines of text and a link that opens your
  own Telegram with the text filled in: you choose the chat and press send. The engine itself sends
  nothing.
- **Numbers from other projects are welcome.** Paste the report into the
  [usage report form](https://github.com/MikhailNikitin9/ai-memory-engine/issues/new?template=usage_report.yml) — it shows how the engine does outside the
  one project it was measured on.

## Updating

```bash
cd /path/to/ai-memory-engine
git pull
bin/mem setup          # brings the environment to the lock file; downloads only if a pinned file changed
bin/down && bin/up     # restarts the service; schema changes in sql/ are applied at start
bin/mem setup --check  # optional: hashes and model cards, no network
bin/mem status
```

The index needs nothing: it is checked before every answer, and when a new version changes how documents
are indexed, they are re-indexed on the next question. Settings files stay valid. The clients keep their
registration — it points at `bin/mem`, which is updated in place.

The rules in a project's own files do not update themselves. After an update run in each project:

```bash
/path/to/ai-memory-engine/bin/mem connect --check
```

When the line `rules` says `outdated`, the project still has the rules of an earlier engine. Run
`mem connect` there and give its output to the project's agent: it lists what changed and the new block,
and the agent brings the file up to date with your yes. The block carries a mark
(`memory-engine-rules-N`); keep it, that is how the check tells the versions apart.

## Commands

```bash
bin/mem setup [--check]                   # install once (network); --check verifies without the network
bin/up                                    # start the database and the service
bin/down                                  # stop both
bin/mem connect [PATH]                    # a task for the project's agent: what to add so the engine works here
bin/mem connect --check [PATH]            # is the project connected: settings, index, tools, rules, git
bin/mem status                            # service, database, models, index, graph, notes

bin/mem search "question" [--checkout PATH] [--in PREFIX] [--history] [--budget N] [--json]
bin/mem search "question" --full          # quote every fragment (the default quotes two, the rest as addresses)
bin/mem search "question" --no-rerank     # without the second model: ~0.25 s, a little less exact
bin/mem search "question" --preset fast   # word search only, no model at all: ~0.13 s
bin/mem search "question" --preset deep   # the second model reads 20 candidates instead of 10
bin/mem search SymbolName                 # a code name: its definition, and the lines where it is called and calls

bin/mem remember "short note" [--task T] [--files a,b] [--pin]   # a note for later sessions (≤ 1 KB, 30 days)
bin/mem notes                             # list the project's notes
bin/mem forget ID                         # delete one

bin/mem stats [--all] [--today|--week|--month] [--json]   # what the engine did: queries, tokens returned, time, matches
bin/mem stats --export FILE               # the same as an anonymous report: numbers only, no names or paths
bin/mem stats --share                     # the report as text, with a link to send it from your own Telegram

bin/mem eval                              # the project's control questions; exit 1 below the pass line
bin/mem mcp                               # MCP over stdin / stdout (what a client runs)
```

Each of them with its real output: [`docs/EXAMPLES.md`](docs/EXAMPLES.md).

Run them inside a connected project, or add `--checkout PATH`. `bin/mem` can be called by its full path from
anywhere, or its folder put on `PATH`.

REST, for other tools: `POST /search`, `POST /status`, `POST /notes`, `GET /notes`, `DELETE /notes/{id}`,
`GET /health`, `POST /mcp` on `http://127.0.0.1:8460`, each except `/health` with
`Authorization: Bearer <token>`.

## FAQ

**Does anything leave my machine?** No. The models run locally; there is no hosted model or search service.
Only `bin/mem setup` uses the network, to download pinned files and verify their hashes.

**Does the engine change my project?** No. It reads the files of the checkout and writes only to its own
database and to `~/.config/memory-engine/`. The one thing you add is the `.memory/` folder.

**What exactly is indexed?** Markdown files under the roots you list. Code is not indexed as text: it comes
through the code-graph export if you configure one, and the engine reads code files only to find the line
of a call. Files matching secret patterns (`.env*`, keys, and what you list in `never`) are never read.

**Do I re-index after editing a document?** No. Before every answer the engine compares the checkout with
its index and indexes what changed.

**Can several projects, branches or worktrees use one engine?** Yes — one service, one database. Every
request names the checkout it is about.

**Why was the first answer slow?** After 15 idle minutes the models are stopped to free memory; the next
question loads them again. A first question to a new project also indexes it.

**The answer says "nothing found" — is that reliable?** On the control and blind questions no correct
answer was ever under "nothing found" or "weak match". The opposite error still exists: see
[Known limits](#known-limits).

**The answer warns that the graph is outdated. What now?** The code graph is an export the project builds
itself; rebuild it. Until then the documents are current, only the code links may be old.

**Can I use it without MCP?** Yes: `bin/mem search` from a shell, or REST.

**Does it work with agents other than Claude Code?** Any MCP client that can start a stdio server should
work; only Claude Code has been tried.

**Which languages?** Word search is built for Russian and English: it reduces words of these two languages
to their stems. Text in any other language is found by meaning only, so word matches there are weaker.
Measured on documents and questions in those two languages; a question in one finds a document in the
other. Session notes are found by words only.

**A port is taken.** Start with other ports: `MEMORY_ENGINE_PORT=8470 MEMORY_ENGINE_DB_PORT=5470 bin/up`.
The same variables must be set for whatever starts `bin/mem`.

**Where are the logs?** `~/.config/memory-engine/service.log`, `embedding.log`, `reranker.log`,
`compose.log`.

**How do I remove a project's index from the database?** There is no command for one project yet. The data
is small and never leaves the machine; removing everything is below.

**How do I remove the engine completely?**

```bash
bin/down
docker volume rm memory-engine_pgdata     # the database with every project's index and notes
rm -rf ~/.config/memory-engine            # models, llama.cpp, credentials, logs
```

Then delete the engine's folder, the `.memory/` folders in the projects, and the MCP registrations.

## Known limits

- **Confident wrong answers.** Some questions that have no answer in the project still get a normal-looking
  answer (2 of 12 control questions) or only the "matched by meaning" line (1 of 12; 3 of 8 on a new blind
  set): the second model rates a wrong passage high.
- **The saving in day-to-day work is not measured.** The quarter in [Results](#results) is for "find and
  answer" questions, three runs per arm, on one project and one machine. In development or review,
  searching is only part of the cost. The measurement also required every answer to be checked against its
  source, so it cannot show whether fuller quotes save that step in practice. Details:
  [`docs/RESULTS.md`](docs/RESULTS.md) sections 8c and 8e,
  [`docs/trials/`](docs/trials/2026-12-13-first-project/MEASUREMENT-3.md).
- **An outdated section can come first** with no warning when a later decision replaced it.
- **The secret check on notes is a safety net, not a guarantee.** On fake secrets it had not seen
  before, the check let 14–23 % through and refused 4–14 % of honest notes. Agents must not put credentials in notes.
- **Call lines** match the name as a whole word, so a comment naming it counts; a caller missing from the
  graph is not found.
- The same name in two programming languages is treated as one name in the code graph.
- A product name shaped like a code name can pull the nearest code name; the answer labels it "nearest".
- MCP over HTTP has not been tried from a real client; only the stdio shim has.

## Development

```bash
uv run pytest -q                        # all tests (database tests skip when it is down)
uv run ruff check . && uv run mypy
```

How to send a change: [`CONTRIBUTING.md`](CONTRIBUTING.md). Rules for agents and the code layout:
[`AGENTS.md`](AGENTS.md) — working with an AI agent? Tell it to read that file first (Claude Code loads it
by itself through `CLAUDE.md`). Found a problem or have a question? Open an issue in this repository.

## License

[Apache-2.0](LICENSE). The repository holds no third-party code. `bin/mem setup` downloads the two Qwen3
models (Apache-2.0), llama.cpp (MIT) and PostgreSQL with pgvector (PostgreSQL License), each pinned to an
exact revision and verified by hash; their sources and licences are listed in [`NOTICE`](NOTICE).
