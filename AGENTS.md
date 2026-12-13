# AGENTS.md

Rules for whoever changes the engine itself, with an AI agent or without. To connect the engine to your own
project, see `README.md` ("Quick start") — this file is not a template for that.

## Project

Memory engine: a local service that gives AI agents the right fragment of a project's knowledge (documents,
code graph, decisions, session notes) through MCP, REST and the CLI `mem`. Stand-alone product; several
projects share one service and one database. Overview and architecture: `README.md`.
Measured results: `docs/RESULTS.md`. Worked examples: `docs/EXAMPLES.md`.

## Hard rules

- **No project specifics in the engine.** No project name, path or wording in code or defaults; they come
  from the project's `memory.toml` (in its root or in `.memory/`). Tests use only `tests/fixtures/`.
- **Nothing leaves the machine.** No hosted model or search service. Network only in `mem setup`.
- **No secrets in the repository.** Generated credentials live in `~/.config/memory-engine/` (mode 600).
- **Own database only.** Never connect to an application, test or production database.
- **Local listeners only** (127.0.0.1), token required.
- **Never a silently stale answer.** Index before answering; if a part is missing, the answer says so.
- **Layering** (`README.md`, Architecture): `domain` and `pipeline` import nothing from `adapters` or `api`; only
  `adapters/postgres` imports the database driver.
- Session memory stores short agent-written notes checked for secrets — never raw transcripts.

## Code layout

```
src/memory_engine/
  domain/      chunk, hit, query and project configuration — no I/O
  ports/       interfaces: embedding, reranker, retriever, index writer, source
  pipeline/    chunker, hashing, fusion, match grade, answer builder, call lines, notes, secret check
  adapters/    postgres/ (all SQL) · llamacpp/ (models) · sources/ (markdown, code graph, decisions, code)
  api/         rest, mcp
  cli/         mem, setup, connect, the MCP stdio shim
sql/           schema changes, applied when the service starts
```

## Working rules

- Branches `feature/<slice>-<slug>` or `bugfix/<slug>`; never commit code to `main`. A pull request per
  slice.
- Minimal change: no refactoring or features beyond the slice. Comments only for a non-obvious why.
- A change that can move the search results records its evaluation numbers in `docs/RESULTS.md`.
- Token economy: send long command output to a file and print the tail.

## Commands

- `bin/mem setup` — once per machine, the only command that uses the network (environment, database
  image, llama.cpp, model). `bin/mem setup --check` downloads nothing and re-runs the model-card check.
- `bin/up` / `bin/down` — start / stop the database (127.0.0.1:5460) and the service (127.0.0.1:8460).
- `bin/mem search "question" [--checkout PATH] [--history] [--in PREFIX] [--preset fast|default|deep] [--full] [--json]`
  — short answer by default (two quotes, the rest as addresses); `--full` quotes every fragment.
- `bin/mem remember "text" [--task T] [--files a,b] [--pin] [--checkout PATH]` — a session note (≤ 1 KB,
  checked for secrets, expires after 30 days unless pinned); matching notes follow the fragments of an answer.
- `bin/mem notes [--checkout PATH]` — list the project's notes; `bin/mem forget ID [--checkout PATH]` — delete one
  of that project.
- `bin/mem eval --checkout PATH` — control questions of that project; exits 1 below the pass line.
- `bin/mem connect [PATH] [--check] [--json]` — read-only: prints a task for the project's agent (settings,
  tools, rules); `--check` says whether the project is connected. It writes nothing into the project or a client's settings.
- `bin/mem status --checkout PATH`
- `bin/mem stats [--checkout PATH] [--all] [--today|--week|--month] [--json] [--export FILE] [--share]` —
  counts of what the engine did (never a saving); `--export` is anonymous; `--share` prints a link and sends nothing.
- `bin/mem mcp` — MCP over stdin/stdout for clients without HTTP; the service itself serves MCP at `/mcp`.
- `uv run pytest -q` — all tests (database tests skip when it is down).
- `uv run ruff check . && uv run mypy`
- Database shell: `docker exec memory-engine psql -U memory -d memory`.
