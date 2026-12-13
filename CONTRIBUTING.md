# Contributing

Thank you for wanting to improve the memory engine. Changes come in as pull requests from a fork; the
maintainer reviews and merges them.

## Before you start

- **A bug or a question** — open an issue; the form asks for what is needed to reproduce it.
- **Numbers from your project** — run `bin/mem stats --share` and paste the anonymous report into the
  "Share usage numbers" issue form. It is the cheapest way to help.
- **A larger change** — open an issue first and say what you want to do. It saves you the work if the
  change does not fit.
- **A security problem** — do not open a public issue. On the repository's **Security** tab press
  **Report a vulnerability**: the report goes to the maintainer privately through GitHub.

## Setting up

```bash
git clone https://github.com/<you>/ai-memory-engine.git && cd ai-memory-engine
bin/mem setup          # once: environment, database image, llama.cpp, two models (network)
bin/up                 # database and service on 127.0.0.1
```

Requirements are in the [README](README.md#requirements).

## Checks to run before a pull request

There is no automatic test run on this repository, so run the checks yourself and paste their last lines
into the pull request:

```bash
uv run pytest -q                        # all tests; the ones that need the database skip when it is down
uv run ruff check . && uv run mypy
```

A change that can move search results — ranking, chunking, the answer layout, thresholds — also needs
numbers: run `bin/mem eval` on a project with control questions before and after, and put both in the pull
request. The test project in `tests/fixtures/corpus` has a small set.

## Rules a change must keep

They are short and they are the point of the product; the full list is in [`AGENTS.md`](AGENTS.md).

**Working with an AI agent?** Tell it to read `AGENTS.md` before it changes anything. Agents that read
`AGENTS.md` by themselves pick it up; Claude Code gets it through `CLAUDE.md`; for any other, say it once at
the start of the session.

- **No project specifics in the engine.** No project name, path or wording in code or defaults. Tests use
  only `tests/fixtures/`.
- **Nothing leaves the machine.** No hosted model or search service; the network is used only by
  `bin/mem setup`.
- **No secrets in the repository**, including in tests: build fake values from pieces so that no line has
  the exact shape of a real key.
- **Local listeners only** (127.0.0.1), token required.
- **Never a silently stale or silently partial answer.** If a part did not run, the answer says so.
- **Layering.** `domain` and `pipeline` import nothing from `adapters` or `api`; only `adapters/postgres`
  imports the database driver. `tests/test_layering.py` checks it.

## Shape of a pull request

- One purpose per pull request, the smallest change that serves it. No refactoring on the side.
- A branch named `feature/<what>` or `bugfix/<what>`.
- Tests for new behaviour; a fixed bug gets a test that failed before the fix.
- Comments only for a non-obvious why.
- If the change alters what a user sees — a command, a flag, a line of the answer — update `README.md`,
  and `docs/EXAMPLES.md` where its output is shown.

## Licence

By contributing you agree that your contribution is licensed under [Apache-2.0](LICENSE), like the rest of
the repository.
