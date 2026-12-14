# Memory engine — examples

Real commands and their real output, module by module. The project is the small test library from
`tests/fixtures/` (ten markdown files in two languages, a code graph of 17 nodes, a decision log), connected
through a `.memory/` folder as the [README](../README.md#connect-a-project) describes. `mem` stands for
`/path/to/ai-memory-engine/bin/mem`; the commands are run inside the project. Long quotes are shortened
with `…`.

Contents: [Setting up](#1-setting-up) · [Documents](#2-searching-documents) ·
[Honest answers](#3-honest-answers) · [Code graph](#4-code-graph) · [Decision log](#5-decision-log) ·
[Filters and modes](#6-filters-and-modes) · [Session notes](#7-session-notes) · [Status](#8-status) ·
[Control questions](#9-control-questions) · [MCP](#10-mcp) · [REST](#11-rest) · [Statistics](#12-statistics) · [Connecting](#13-connecting-a-project)

## 1. Setting up

The whole integration — one file in one folder:

```toml
# .memory/memory.toml
[project]
name = "library"

[documents]
roots = ["docs", "README.md", "credentials"]
exclude = ["docs/drafts/**"]
history = ["docs/archive/**", "**/LOG.md"]
never = ["credentials/**"]

[graph]
path = "graph/graph.json"

[decisions]
index = "docs/DECISIONS.md"
bodies = "docs/decisions/*.md"

[eval]
questions = ".memory/questions.yml"
```

```bash
echo ".memory/" >> .git/info/exclude     # keep it out of the project's history, without touching .gitignore
```

## 2. Searching documents

**A plain question.** The first question indexes the project and says so. Two passages are quoted, the rest
are addresses to read when needed.

```text
$ mem search "How long can a reader keep a borrowed book?"
# project library · HEAD 9e9e842 · 21 matches
# index: 10 of 10 files re-indexed just now
1. docs/lending.md:1-8 · Lending rules > Loan period [fulltext+semantic]
   A reader can keep a borrowed book for 21 days. The period starts on the day the book leaves the desk,
   not on the day it was reserved. The limit is set by `LENDING_MAX_DAYS` and applies to every branch …
2. docs/lending.md:10-13 · Lending rules > Renewals [fulltext+semantic]
   A loan can be renewed twice, each time for 14 more days, unless another reader has reserved the same
   title. Renewal is refused once the book is overdue; the reader has to bring it back first.
3. docs/decisions/2026-01.md:9-13 · 2026-01-12 — Loans are renewed by e-mail request (LIB-7) · decision 2026-01-12, superseded
4. docs/lending.md:15-19 · Late returns
5. docs/lending.md:21-24 · Reservations
6. docs/api.md:15-18 · Reserve a copy
7. README.md:11-14 · Where things are
# more: read path:lines for the full text · narrow with in=docs/ · all quotes with detail=full
```

How to read a line: `path:lines · heading trail [search legs that found it]`. `[fulltext+semantic]` means
both the words and the meaning matched.

**A question in another language** works the same way:

```text
$ mem search "Сколько живёт сессия читателя?"
# project library · HEAD 9e9e842 · 20 matches
1. docs/sessions.md:1-9 · Сессии читателей > Срок жизни сессии [fulltext+semantic]
   Сессия читателя живёт тридцать минут без действий и не дольше двенадцати часов в сумме. Каждое
   обращение к сервису продлевает сессию. Срок задаётся параметром `SESSION_IDLE_MINUTES`; …
2. docs/sessions.md:16-20 · Сессии читателей > Завершение сессий [fulltext+semantic]
   При смене пароля все сессии читателя завершаются немедленно, кроме той, в которой пароль был изменён. …
3. docs/lending.md:1-8 · Loan period
…
```

**A question in one language about a document in another.** Words cannot match, meaning does — and the
answer says so:

```text
$ mem search "when is a reader logged out for inactivity"
# project library · HEAD 9e9e842 · 20 matches
# left out of the ranking: fulltext (its best hit covers 34% of the question's key words)
# matched by meaning, not by the question's words — check the passage before relying on it
1. docs/sessions.md:1-9 · Сессии читателей > Срок жизни сессии [semantic]
   … Сессия читателя живёт тридцать минут без действий и не дольше двенадцати часов в сумме. …
2. docs/lending.md:1-8 · Lending rules > Loan period [semantic]
   …
```

## 3. Honest answers

**The project does not hold the answer.** No quotes, a short answer, the nearest sections only as addresses:

```text
$ mem search "how do I export customers to a spreadsheet"
# project library · HEAD 9e9e842 · 20 candidates
# nothing found: neither the question's words nor the second model match any section — most likely not in the project's documents. Nearest, not an answer:
- docs/guides/import.md:8-12 · Running the import
- docs/guides/import.md:1-6 · File format
- docs/guides/import.md:14-16 · Large catalogues
```

**The code graph is older than the checkout.** Documents are current; the code links carry a warning:

```text
$ mem search send_reminder
# project library · HEAD 9e9e842 · 21 matches
# graph of 2026-12-13 20:38, built at commit 629efd61 — not the current HEAD 9e9e842: code links may be outdated
…
```

**A part of the search did not run** (here a project without a `[graph]` section):

```text
# not available: graph (no [graph] in memory.toml)
```

## 4. Code graph

Needs `[graph]` in the settings: a node-link JSON export that the project builds itself (for example with
graphify). The engine reads it; it does not build it.

**A code name** — its definition, what it is linked to, and the documents that mention it:

```text
$ mem search send_reminder
# 2 linked to what the question names, one step away (graph), not ranked against the fragments
- src/library/notify.py:1 · notify.py contains send_reminder()
- src/library/notify.py:1 · send_reminder() references DueClock
1. src/library/notify.py:1 · send_reminder() [graph]
   function send_reminder(), defined here
2. docs/decisions/2026-01.md:1-7 · Decisions — 2026-01 > 2026-01-20 — Reminders are queued by the worker, not sent by the web process [fulltext+semantic] · decision 2026-01-20, active
   … **Decision:** the web process only records that a reminder is due; the background worker sends it. …
3. docs/DECISIONS.md:1-7 · Decision log — index
…
```

**Who calls a function** — the address is the line of the call, not the line where the caller is defined:

```text
$ mem search "who calls renew_loan"
# project library · HEAD 58b0568 · 21 matches
# 2 linked to what the question names, one step away (graph), not ranked against the fragments
- src/library/scheduler.py:13 · .run() calls renew_loan()
- src/library/loans.py:1 · loans.py contains renew_loan()
1. docs/api.md:10-13 · HTTP interface > Renew a loan [exact+semantic]
   `POST /api/v1/loans/{id}/renew` extends a loan. The handler is `renew_loan`; it answers 409 when the
   title is reserved by somebody else and 422 when the loan is overdue. …
2. src/library/loans.py:1 · renew_loan() [graph]
   function renew_loan(), defined here
```

**What a function calls** — the callee's definition, and the line of the call:

```text
$ mem search "what does LoanScheduler.run call"
# graph: `LoanScheduler.run` not found; nearest symbol `run`
- src/library/loans.py:1 · .run() calls renew_loan() (called at src/library/scheduler.py:13)
- src/library/scheduler.py:11 · LoanScheduler method .run()
- src/library/scheduler.py:12 · .run() references DueClock
```

**A misspelt name** is matched to the nearest one, and the answer says which. A caller whose file is gone is
labelled instead of guessed:

```text
$ mem search LoanSchedular
# graph: `LoanSchedular` not found; nearest symbol `LoanScheduler`
- src/library/gone.py:3 · purge_sessions() calls LoanScheduler (file not in this checkout) (definition line; call not located)
- src/library/scheduler.py:1 · scheduler.py contains LoanScheduler
- src/library/scheduler.py:12 · LoanScheduler method .run()
1. src/library/scheduler.py:11 · LoanScheduler [graph]
```

## 5. Decision log

Needs `[decisions]` in the settings. The index is one line per decision
(`- 2026-01-20 · active · [Title](decisions/2026-01.md)`), the bodies sit under headings
`## 2026-01-20 — Title`. A fragment that is a decision carries its date and status, so an agent sees at once
whether it is still valid:

```text
$ mem search "why are reminders queued by the worker"
# project library · HEAD 9e9e842 · 20 matches
1. docs/decisions/2026-01.md:1-7 · Decisions — 2026-01 > 2026-01-20 — Reminders are queued by the worker, not sent by the web process [fulltext+semantic] · decision 2026-01-20, active
   **Context:** a slow mail server made the reader's page wait for the reminder to be sent. **Decision:**
   the web process only records that a reminder is due; the background worker sends it. **Consequences:** …
2. docs/architecture.md:10-20 · Architecture > Background jobs [fulltext+semantic]
   The worker runs `LoanScheduler`, which wakes every hour, finds loans that fall due the next day …
3. docs/DECISIONS.md:1-7 · Decision log — index
…
# next to 1 — after: docs/decisions/2026-01.md:9-13 · 2026-01-12 — Loans are renewed by e-mail request (LIB-7)
```

A replaced decision is labelled too: `· decision 2026-01-12, superseded`.

## 6. Filters and modes

**Include history.** Files listed under `history` stay out of ordinary answers and come marked when asked
for:

```text
$ mem search "lending rules" --history
1. docs/lending.md:1-8 · Lending rules > Loan period [fulltext+semantic]
   …
2. docs/archive/old-lending.md:1-6 · Lending rules before the reform > Loan period [fulltext+semantic] (history)
   In the old scheme a reader could keep a borrowed book for 60 days and there was no fee for a late
   return. This document is kept for history only; the current rules are in `docs/lending.md`.
```

**Only one folder:**

```text
$ mem search "renew a loan" --in docs/api
# project library · HEAD 58b0568 · 3 matches
1. docs/api.md:10-13 · HTTP interface > Renew a loan [fulltext+semantic]
   `POST /api/v1/loans/{id}/renew` extends a loan. The handler is `renew_loan`; …
```

**Without any model** — word search only, about 0.13 s; note `[fulltext]` alone:

```text
$ mem search "How long can a reader keep a borrowed book?" --preset fast
# project library · HEAD 9e9e842 · 14 matches
1. docs/lending.md:1-8 · Lending rules > Loan period [fulltext]
   A reader can keep a borrowed book for 21 days. …
```

**Other switches:**

```bash
mem search "question" --no-rerank     # all four legs, no second model: about 0.25 s
mem search "question" --preset deep   # the second model reads 20 candidates instead of 10
mem search "question" --full          # a quote for every fragment (the old, longer layout)
mem search "question" --budget 600    # a smaller answer
mem search "question" --checkout /path/to/project   # from outside the project
```

**For scripts** — the same answer as JSON, with timings and the grade of the match:

```text
$ mem search "How long can a reader keep a borrowed book?" --no-rerank --json
{
  "project": "library",
  "head": "9e9e842",
  "preset": "default",
  "files_reindexed": 0,
  "files_seen": 10,
  "leg_ms": {"fulltext": 1.18, "exact": 0.02, "semantic": 58.34, "graph": 2.02},
  "missing": {},
  "match": "sure",
  "graph_stale": true,
  "fragments": [
    {"path": "docs/lending.md", "line_start": 1, "line_end": 8,
     "heading_trail": "Lending rules > Loan period", "quote": "A reader can keep …",
     "status": "current", "legs": ["fulltext", "semantic"], "truncated": false}
  ],
  …
}
```

`match` is one of `sure`, `meaning`, `weak`, `none`.

## 7. Session notes

Short notes an agent leaves for later sessions: at most 1 KB, checked for secrets, gone after 30 days unless
pinned. They are never mixed with the project's documents.

**Write one:**

```text
$ mem remember "Renewal limit is checked in renew_loan(); the API returns 409 when a reservation exists" --task LIB-12 --files src/library/loans.py
remembered as note 415 · expires 2027-01-12 · branch main, commit 9e9e842f7, files: 1
```

**A note that looks like a secret is refused**, and nothing is stored:

```text
$ mem remember "db password is hunter2hunter2 for the staging box"
mem: note refused: it seems to hold a secret (password or token assignment); nothing was stored — write the note without the value; …
```

**A later question that matches** gets the note after the fragments, clearly apart:

```text
$ mem search "renew a loan when another reader reserved it"
1. docs/lending.md:10-13 · Lending rules > Renewals [fulltext+semantic]
   …
# notes written by agents in earlier sessions, 1 match — not project documents, not ranked; check them against the code
- 2026-12-13 · branch main · 9e9e842f7 · task LIB-12 · Renewal limit is checked in renew_loan(); the API returns 409 when a reservation exists
```

**List and delete:**

```text
$ mem notes
 415 · 0 min old · expires in 30 d · branch main · task LIB-12 · Renewal limit is checked in renew_loan(); …
$ mem forget 415
note 415 deleted
$ mem notes
no notes for this project
```

`--pin` keeps a note for good.

## 8. Status

```text
$ mem status
service   up · 127.0.0.1:8460 · pid 35537 · memory 73 MB
database  up · 149 MB on disk · container memory 52.79MiB · extensions: pg_trgm 1.6, vector 0.8.6
legs      exact, fulltext, graph, semantic · not available: none
model     qwen3-embedding-0.6b@370f27d7550e:Q8_0:1024: loaded · pid 35599 · memory 904 MB (peak 904 MB) · stops after 900 s without use
reranker  qwen3-reranker-0.6b@a02f48bb4f05:Q8_0: loaded · pid 35600 · memory 908 MB (peak 908 MB) · stops after 900 s without use
project   library: 1 checkouts, 10 files (2 history), 29 chunks, 32 identifiers
checkout  /path/to/library: project library, HEAD 9e9e842, 10 files, last seen 2026-12-13 19:38:42
vectors   29 of 29 sections
graph     17 nodes, 17 edges (14 extracted), 13 symbols · built 2026-12-13 20:38 at commit 629efd61cb66 — not the current HEAD 9e9e842f7df5: code links may be outdated, imported 2026-12-13 19:38:27
decisions 4 (3 point at their section)
notes     1 live (agent-written; `mem notes` lists them)
```

What to look at: `legs … not available` (a part of the search is off), `vectors N of M` (meaning search is
still catching up after a first indexing), the `graph` line (is the export current).

## 9. Control questions

A project can keep its own questions with the expected place of the answer, and check the engine against
them after any change — its own, or an update of the engine.

```yaml
# .memory/questions.yml
questions:
  - q: "How long can a reader keep a borrowed book?"
    path: docs/lending.md
    heading: "Loan period"
    kind: words
  - q: "Which Kubernetes ingress controller terminates TLS?"   # the project has no answer
    kind: none
```

```text
$ mem eval
project library · checkout /path/to/library · HEAD 9e9e842 · preset default · 8 questions
 1 top1  words       1246 ms   284 tok  best 0.9999  How long can a reader keep a borrowed book?
 2 top1  words       1298 ms   298 tok  best 0.9999  What happens when a book is returned late?
 3 top1  words       1371 ms   387 tok  best 1.0000  Сколько живёт сессия читателя?
 4 top1  wordform    1535 ms   445 tok  best 0.9999  как завершаются сессии при смене пароля
 5 top2  identifier  1366 ms   423 tok  best 0.9998  LoanScheduler
 6 top1  identifier  1412 ms   474 tok  best 0.9988  where is LoanSchedular configured
 7 top2  identifier  1431 ms   461 tok  best 0.9997  renew_lo
 8 top1  none        1355 ms   101 tok  best 0.0002  Which Kubernetes ingress controller terminates TLS?

top 5: 8/8   top 1: 6/8
answer tokens (estimate): median 405, max 474 (budget 1500)
query time, warm: median 1369 ms, max 1535 ms
pass line: met
```

The command exits with 1 when the pass line is not met, so it can guard a script.

## 10. MCP

**Register for Claude Code** (stored in your own settings for this project, not in the repository), then
check:

```bash
claude mcp add memory -- /path/to/ai-memory-engine/bin/mem mcp
claude mcp list
```

**What the client and the server say to each other** — useful when a client does not see the tools. The
shim reads JSON-RPC lines on stdin:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"example","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"memory_search","arguments":{"checkout":"/path/to/library","query":"late return fee","preset":"fast"}}}' \
  | mem mcp
```

It answers with the protocol version `2025-06-18` and the server `memory-engine`, then the four tools
`memory_search`, `memory_status`, `memory_remember`, `memory_stats`, then the same text a shell would get:

```text
# project library · HEAD 58b0568 · 4 matches
1. docs/lending.md:15-19 · Lending rules > Late returns [fulltext]
   When a book is returned late the reader pays a fee of ten cents for every day after the due date,
   capped at the price of the book. Three late returns in a year suspend the reader's card for a month. …
```

**What an agent sends** — typical tool calls:

```json
{"name": "memory_search", "arguments": {"checkout": "/path/to/library", "query": "who calls renew_loan"}}
{"name": "memory_search", "arguments": {"checkout": "/path/to/library", "query": "loan period", "in": "docs/", "rerank": false}}
{"name": "memory_search", "arguments": {"checkout": "/path/to/library", "query": "old lending rules", "history": true, "detail": "full"}}
{"name": "memory_remember", "arguments": {"checkout": "/path/to/library", "text": "Renewal limit is checked in renew_loan()", "task": "LIB-12", "files": ["src/library/loans.py"]}}
{"name": "memory_status", "arguments": {"checkout": "/path/to/library"}}
```

## 11. REST

For tools that are not MCP clients. The token is read from its file at call time and never written into a
script or a repository:

```bash
curl -s http://127.0.0.1:8460/search \
  -H "Authorization: Bearer $(cat ~/.config/memory-engine/token)" \
  -H 'Content-Type: application/json' \
  -d '{"checkout": "/path/to/library", "query": "What happens when a book is returned late?", "preset": "fast"}'
```

The reply is the JSON of section 6; its field `text` holds the ready answer as an agent would see it, and
each fragment looks like this:

```json
{"path": "docs/lending.md", "line_start": 15, "line_end": 19,
 "heading_trail": "Lending rules > Late returns",
 "quote": "When a book is returned late the reader pays a fee of ten cents for ev…",
 "status": "current", "legs": ["fulltext"], "truncated": false, "call_path": "", "call_lines": []}
```

Other routes: `POST /status`, `POST /notes`, `GET /notes`, `DELETE /notes/{id}`, `GET /health`. A request
that carries an `Origin` header is refused, so a web page cannot call the service.

## 12. Statistics

What the engine did for a project — counts, never a claimed saving:

```text
$ mem stats
# memory engine · project library · all time
queries 6 · 2 sessions · tokens returned 1 441 (median 258) · answer time median 50 ms
match: sure 5 · by meaning 0 · weak 0 · nothing found 1
modes: fast 4 · default 2 · second model ran 2 times
# counts of what the engine did. What a session saved is not measured here: that needs a run without the engine to compare with.
```

Inside an agent session the tool `memory_stats` answers for that session only:

```json
{"name": "memory_stats", "arguments": {"checkout": "/path/to/library"}}
```

```text
# memory engine · project library · this session (since 22:42)
queries 2 · tokens returned 528 (median 264) · answer time median 50 ms
match: sure 2 · by meaning 0 · weak 0 · nothing found 0
modes: fast 2 · second model ran 0 times
```

Other scopes and periods:

```bash
mem stats --week          # the last seven days
mem stats --all --month   # every project of this machine, the last thirty days
mem stats --json          # the same numbers for a script
```

**An anonymous report to share** — numbers only; project names are replaced:

```text
$ mem stats --export report.json
$ cat report.json
{"engine": "0.4.0", "platform": {"system": "Darwin", "machine": "arm64"}, "period": "all",
 "projects": [{"project": "project-1", "queries": 6, "sessions": 2, "tokens": 1441, "tokens_median": 257.5,
               "match": {"sure": 5, "none": 1}, "presets": {"fast": 4, "default": 2}, "reranked": 2, …}]}
```

```text
$ mem stats --share
memory engine 0.4.0 on Darwin arm64, all time
project-1: 6 queries, 2 sessions, 1 441 tokens returned (median 258), answer time median 50 ms; match: sure 5, …

nothing is sent until you open the link and press send:
https://t.me/share/url?url=…&text=…
```

The link opens your own Telegram with the text filled in; you choose the chat. The engine sends nothing.
To send the report to the maintainer, paste it into the
[usage report form](https://github.com/MikhailNikitin9/ai-memory-engine/issues/new?template=usage_report.yml).

## 13. Connecting a project

`mem connect` reads the project and prints a task for its AI agent. It changes nothing.

```text
$ cd /path/to/library && mem connect
# Connect this project to the memory engine — a brief for its AI agent

`mem connect` only looked and changed nothing. **Your task: connect this project now.** Do the steps under
"To do" in order, fitted to the project, asking your person before each change; then run the checks and
report what you changed.

## Found
- root: `/path/to/library` (git checkout)
- settings: none
- markdown: `docs/` (8), `README.md`
- agent rules files: `CLAUDE.md`; none mentions `memory_search`
- `.memory/`: not ignored by git
- Claude Code: on PATH; server `memory` not registered for this project
- engine service: answers
…

## To do
1. **Settings.** Create `.memory/memory.toml` … (a proposed file follows)
2. **Hide the folder from git.** Append the line `.memory/` to `.git/info/exclude` …
3. **Register the tools.** In the project root run `claude mcp add memory -- /path/to/bin/mem mcp`. …
4. **Rules.** Add this block to the file the project's agent reads … Append; never replace … (the block follows)

## Check
- Ask one real question in words, not an exact name, …; the first one indexes the project.
- `mem connect --check`: settings and index must say `ok`.
```

After the agent has done it and one question was asked:

```text
$ mem connect --check
settings  ok — .memory/memory.toml (project library)
index     ok — 9 documents, 26 sections
tools     ok — server `memory` is registered for this project
rules     ok — CLAUDE.md mentions `memory_search`
git       ok — .memory/ does not show in `git status`
```

Run again on a connected project, `mem connect` says `Nothing is missing: settings, tools and rules are in
place and up to date.`

After the engine was updated, a project may still hold the rules of the earlier version:

```text
$ mem connect --check
…
rules     outdated — rules of an earlier engine in CLAUDE.md — run `mem connect` for what changed
$ mem connect
…
## To do
1. **Update the rules.** These name `memory_search` under rules of an earlier engine: `CLAUDE.md`. Where a
file holds the engine's block, bring that block up to the one below … Keep the mark; never replace or
reorder anything else. New since then: an exact name goes to grep, not to the engine; … (the block follows)
```

